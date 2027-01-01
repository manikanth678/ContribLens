"""Register a sampling frame, collect bounded batches, or import a pinned audit."""

import json
import os
import time
from collections import Counter

from backend.inputs import parse_issue
from benchmarks.blind.packet import make_packet
from benchmarks.blind.protocol import (
    HISTORY,
    HISTORY_SHA,
    PLAN,
    VERSION,
    case_id,
    catalog,
    check_urls,
    decode,
    encoded,
    external,
    protocol_hash,
    read_csv,
    read_json,
    repository,
    require,
    timestamp,
    write_new,
)
from benchmarks.dataset import sha
from benchmarks.evaluate import _prepare_snapshot
from benchmarks.snapshots import utc
from engine.schema import validate_evidence

FRAME_FIELDS = ["url", "stratum", "public_issue_verified_at"]


def register(frame, study):
    rows, digest = read_csv(frame, FRAME_FIELDS)
    excluded = {repository(r["url"]) for r in catalog()}
    candidates = {s: [] for s in PLAN["strata"]}
    seen = set()
    for row in rows:
        url = row["url"]
        require(row["stratum"] in candidates, "Unknown sampling stratum.")
        require(repository(url) not in excluded and case_id(url) not in seen,
                "Duplicate issue or repository overlapping v1.")
        timestamp(row["public_issue_verified_at"])
        seen.add(case_id(url))
        candidates[row["stratum"]].append(dict(row, case_id=case_id(url)))

    # Allocate scarce strata first; ties and capture order are independent of input order.
    counts = Counter()
    selected = []
    for name, needed in PLAN["strata"].items():
        for item in sorted(candidates[name], key=lambda r: r["case_id"]):
            repo = repository(item["url"])
            if counts[repo] < PLAN["maximum_per_repository"]:
                selected.append(item)
                counts[repo] += 1
                needed -= 1
                if not needed:
                    break
        require(not needed, f"Insufficient eligible candidates in {name}.")
    check_urls([r["url"] for r in selected], VERSION)
    roster = {
        "version": VERSION, "protocol_sha256_lf": protocol_hash(), "registered_at": utc(),
        "frame_sha256": digest, "cases": sorted(selected, key=lambda r: r["case_id"]),
    }
    study = external(study)
    study.mkdir()
    (study / "captures").mkdir()
    return write_new(study / "roster.json", encoded(roster))


def _roster(study, digest):
    roster = read_json(study / "roster.json", digest)
    require(roster.keys() == {"version", "protocol_sha256_lf", "registered_at", "frame_sha256", "cases"}
            and roster["version"] == VERSION and roster["protocol_sha256_lf"] == protocol_hash(),
            "Roster version or code mismatch.")
    rows = roster["cases"]
    check_urls([r["url"] for r in rows], VERSION)
    registered = timestamp(roster["registered_at"])
    require(Counter(r["stratum"] for r in rows) == PLAN["strata"]
            and [r["case_id"] for r in rows] == sorted(r["case_id"] for r in rows)
            and all(r.keys() == {*FRAME_FIELDS, "case_id"} and r["case_id"] == case_id(r["url"])
                    and timestamp(r["public_issue_verified_at"]) <= registered for r in rows),
            "Invalid registered selection.")
    return rows, registered


def _failure(errors):
    return {
        "fetched_at": utc(), "retrieval_status": "failed", "issue": None, "comments": [],
        "pull_requests": [], "reviews": [], "pr_discovery_scope": [], "errors": errors,
    }


def _retrieve(url):
    # The only network entry point. Never use the labeled evaluator to collect a blind case.
    from backend.retriever import retrieve_evidence

    owner, repo, number = parse_issue(url)
    try:
        original = retrieve_evidence(f"{owner}/{repo}", number)
    except Exception:  # noqa: BLE001 - keep unexpected collector failures in the scheduled cohort.
        # Record the failed attempt; do not expose exception contents or silently replace it.
        return _failure([{"source": "retrieval", "error": "RetrievalError"}])
    data = _prepare_snapshot(original, url=url)
    if not data.get("fetched_at") or data.get("retrieval_status") not in ("complete", "partial", "failed"):
        return _failure(data.get("errors") or [{"source": "evidence", "error": "InvalidCapture"}])
    if data.get("retrieval_status") == "complete":
        # Classification is forbidden at this stage. A masked offer could change
        # availability, so abstain conservatively without running either version.
        try:
            validate_evidence(data, now=timestamp(data["fetched_at"]))
            if "pr_discovery_scope" not in data:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            data["retrieval_status"] = "partial"
            data.setdefault("errors", []).append({"source": "evidence", "error": "InvalidCompleteEnvelope"})
            data.setdefault("pr_discovery_scope", [])
            data.setdefault("reviews", [])
        if b"[REDACTED]" in encoded(data):
            data["retrieval_status"] = "partial"
            data["errors"].append({"source": "evidence", "error": "RedactedEvidence"})
    return data


def capture(study, digest, limit, approved):
    require(approved is True and type(limit) is int and 1 <= limit <= PLAN["maximum_live_batch"],
            "Explicit read-only approval and a bounded batch size are required.")
    require(bool(os.environ.get("GITHUB_TOKEN", "").strip()), "Authenticated read-only access required.")
    study = external(study)
    rows, _ = _roster(study, digest)
    directory = external(study / "captures")
    pending = [row for row in rows if not (directory / f"{row['case_id']}.json").exists()]
    require(pending, "All registered cases have already been attempted.")
    receipts = []
    for row in pending[:limit]:
        if receipts:
            time.sleep(2.2)
        cid = row["case_id"]
        data = _retrieve(row["url"])
        record = {
            "case_id": cid, "roster_sha256": digest,
            "snapshot_sha256": sha(encoded(data)), "evidence": data,
        }
        receipt = write_new(directory / f"{cid}.json", encoded(record))
        receipts.append({"case_id": cid, "sha256": receipt, "status": data["retrieval_status"]})
        if any(e.get("status") in (401, 403, 429) or e.get("error") in (
            "GitHubRateLimitError", "MissingVerifiedLinkCoverage", "PublicRepositoryError", "RetrievalError"
        ) for e in data["errors"]):
            break
    return receipts


def prepare(study, digest, destination):
    study = external(study)
    rows, registered = _roster(study, digest)
    directory = external(study / "captures")
    require({p.name for p in directory.iterdir()} == {f"{r['case_id']}.json" for r in rows},
            "All scheduled captures, including failures, are required.")
    snapshots = {}
    for row in rows:
        cid = row["case_id"]
        record = decode(external(directory / f"{cid}.json").read_bytes())
        content = encoded(record["evidence"])
        require(record.keys() == {"case_id", "roster_sha256", "snapshot_sha256", "evidence"}
                and record["case_id"] == cid and record["roster_sha256"] == digest
                and record["snapshot_sha256"] == sha(content)
                and registered <= timestamp(record["evidence"]["fetched_at"]),
                f"{cid}: capture does not match registration.")
        snapshots[row["url"]] = content
    return make_packet(destination, VERSION, digest, snapshots)


def historical(source, destination):
    """Expose only verified evidence for the 99 existing issues in the 31 December archive."""
    content = (source / "evaluation_report.json").read_bytes()
    require(sha(content) == HISTORY_SHA, "Expected the original hosted report from run 52898280849.")
    require(not external(destination).is_relative_to(source.resolve()),
            "Use a new destination outside the historical archive.")
    rows = {r["case_id"]: r for r in json.loads(content)["real"]["rows"]}
    snapshots = {}
    for item in catalog():
        cid = item["case_id"]
        row = rows[cid]
        raw = (source / "snapshots" / f"{cid}.json").read_bytes()
        require(sha(raw) == row["snapshot_sha256"] and item["url"] == row["url"]
                and json.loads(raw)["fetched_at"] == row["retrieved_at"],
                "Historical snapshot mismatch.")
        if item["mode"] == "live":
            snapshots[item["url"]] = raw
    return make_packet(destination, HISTORY, HISTORY_SHA, snapshots)
