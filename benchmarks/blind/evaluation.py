"""Offline prediction, verification and one external label join for blind-v2."""

import platform
import random
import re
from collections import Counter, defaultdict
from statistics import quantiles

from benchmarks.blind.packet import open_packet
from benchmarks.blind.protocol import (
    PLAN,
    VERSION,
    encoded,
    external,
    read_json,
    repository,
    require,
    timestamp,
    write_new,
)
from benchmarks.dataset import STATUSES
from benchmarks.reporting import metrics, ratio, summarize, validate_result
from benchmarks.snapshots import utc
from engine.classifier import classify_if_complete


def _inputs(folder, commitment_path, digest):
    commitment = read_json(commitment_path, digest)
    require(commitment.keys() == {"version", "packet_sha256", "labels_sha256", "sealed_at"}
            and commitment["version"] == VERSION
            and re.fullmatch("[a-f0-9]{64}", commitment["labels_sha256"]),
            "A blind-v2 label commitment is required.")
    packet = open_packet(folder, commitment["packet_sha256"])
    require(packet.manifest["version"] == VERSION and
            timestamp(packet.manifest["frozen_at"]) <= timestamp(commitment["sealed_at"]),
            "Wrong packet version or label freeze time.")
    return packet, commitment


def _predictions(packet):
    rows = []
    for cid, case in packet.cases.items():
        clock = timestamp(case["captured_at"])
        try:
            status = classify_if_complete(packet.evidence[cid], now=clock, raise_on_error=True)["status"]
            if status not in STATUSES:
                status = None
        except Exception:  # noqa: BLE001 - unexpected classifier failures must remain uncredited.
            status = None  # Missing prediction: retain valid retrieval in the denominator.
        require(case["retrieval_status"] == "complete" or status in ("gray", None),
                "Safety violation: non-Gray recommendation on incomplete evidence.")
        rows.append({
            "case_id": cid, "snapshot_sha256": case["snapshot_sha256"],
            "classification_clock": case["captured_at"], "predicted": status,
        })
    return rows


def predict(folder, commitment_path, digest, output):
    """The prediction worker only sees the packet and a whole-file commitment."""
    packet, commitment = _inputs(folder, commitment_path, digest)
    output = external(output)
    require(not output.exists() and not output.is_relative_to(external(folder)),
            "Use a new prediction file outside the packet.")
    started = utc()
    require(timestamp(started) >= timestamp(commitment["sealed_at"]), "Premature prediction.")
    rows = _predictions(packet)
    result = {
        "version": VERSION, "packet_sha256": packet.digest, "commitment_sha256": digest,
        "python": platform.python_version(), "started_at": started, "finished_at": utc(), "rows": rows,
    }
    return write_new(output, encoded(result)), any(r["predicted"] is None for r in rows)


def replay(folder, commitment_path, digest, predictions, predictions_sha256):
    """Verify byte commitments and reproduce every decision without opening labels."""
    packet, commitment = _inputs(folder, commitment_path, digest)
    saved = read_json(predictions, predictions_sha256)
    require(saved.keys() == {"version", "packet_sha256", "commitment_sha256", "python",
                             "started_at", "finished_at", "rows"}
            and saved["version"] == VERSION and saved["commitment_sha256"] == digest
            and saved["packet_sha256"] == packet.digest and saved["python"] == platform.python_version()
            and timestamp(commitment["sealed_at"]) <= timestamp(saved["started_at"])
            <= timestamp(saved["finished_at"]), "Prediction provenance mismatch.")
    require(saved["rows"] == _predictions(packet), "Offline replay differs from frozen predictions.")
    return packet, commitment, saved


def _failures(data):
    # Include only fixed categories. Never copy error text, URLs or private records.
    for err in data["errors"]:
        source = err["source"].split("[")[0]
        if err.get("status") == 404 and source == "issue":
            yield "root_404"
        elif err.get("status") == 404 and source in ("pull_request", "reference"):
            yield "reference_or_pr_404"
        elif err["error"] == "GitHubRateLimitError" or err.get("status") == 429:
            yield "rate_limit"
        elif err["error"] == "RedactedEvidence":
            yield "redaction"
        elif source in ("timeline", "comments", "reviews", "verified_links", "issue",
                        "pull_request", "pull_requests", "repository", "evidence"):
            yield source
        else:
            yield "other"


def _repository_intervals(rows, cases):
    """Resample whole repositories, retaining the scheduled failure denominators."""
    groups = defaultdict(list)
    for row in rows:
        groups[repository(cases[row["case_id"]]["url"])].append(row)
    clusters = [groups[name] for name in sorted(groups)]
    config = PLAN["repository_bootstrap"]
    rng = random.Random(config["seed"])
    draws = {k: [] for k in ("accuracy", "macro_f1", "false_available_rate", "coverage")}
    for _ in range(config["resamples"]):
        sample = [row for _ in clusters for row in rng.choice(clusters)]
        result = metrics(sample)
        result["coverage"] = ratio(sum(r["eligible"] for r in sample), len(sample))
        for key, values in draws.items():
            if result[key] is not None:
                values.append(result[key])
    intervals = {}
    for key, values in draws.items():
        bounds = None
        if len(values) >= 2:
            cuts = quantiles(values, n=40, method="inclusive")
            bounds = [round(cuts[0], 4), round(cuts[-1], 4)]
        intervals[key] = {"defined_resamples": len(values), "percentile_95": bounds}
    return {**config, "repositories": len(groups), "intervals": intervals}


def score(folder, private, digest, predictions, predictions_sha256):
    from benchmarks.blind.annotations import verified_labels

    private = external(private)
    output = private / "result.json"
    require(not output.exists(), "This freeze has already been scored.")
    packet, commitment, saved = replay(folder, private / "commitment.json", digest,
                                       predictions, predictions_sha256)
    labels = verified_labels(packet, private, commitment)
    rows = []
    failures = Counter()
    for prediction in saved["rows"]:
        cid = prediction["case_id"]
        data = packet.evidence[cid]
        failures.update(set(_failures(data)))
        expected, predicted = labels["labels"][cid], prediction["predicted"]
        eligible = data["retrieval_status"] == "complete"
        correct = eligible and expected == predicted
        diagnostic = ("evaluation_error" if predicted is None else "operational_failure" if not eligible
                      else "correct" if correct else "classification_disagreement")
        rows.append({
            "case_id": cid, "expected": expected, "predicted": predicted, "eligible": eligible,
            "correct": correct, "attempted": True, "adjudicated": eligible, "split": None,
            "retrieval_status": data["retrieval_status"], "diagnostic": diagnostic,
        })
    summary = summarize(rows)
    validate_result(summary)
    gray = sum(r["predicted"] == "gray" for r in rows)
    incomplete = summary["complete_retrieval"]["total"] != len(rows) or bool(summary["unscored_predictions"])
    report = {
        "version": VERSION, "status": "incomplete" if incomplete else "completed",
        "evidence_source": "offline replay of frozen public captures", "label_source": labels["provenance"],
        "engine_sha256_lf": PLAN["engine_sha256_lf"], "protocol_sha256_lf": packet.manifest["protocol_sha256_lf"],
        "roster_sha256": packet.manifest["source_sha256"], "packet_sha256": packet.digest,
        "commitment_sha256": digest, "labels_sha256": commitment["labels_sha256"],
        "predictions_sha256": predictions_sha256, "python": saved["python"],
        "evidence_frozen_at": packet.manifest["frozen_at"], "labels_sealed_at": commitment["sealed_at"],
        "predictions_finished_at": saved["finished_at"], "scored_at": utc(),
        "annotation": labels["annotation"], "metrics": summary, "gray_predictions": gray,
        "gray_prediction_rate": ratio(gray, len(rows)), "retrieval_failure_cases_by_category": dict(failures),
        "false_green_review_required": bool(summary["false_available_count"]),
        "repository_bootstrap": _repository_intervals(rows, packet.cases),
    }
    return write_new(output, encoded(report)), incomplete or report["false_green_review_required"]
