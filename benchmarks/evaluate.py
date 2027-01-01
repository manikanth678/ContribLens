"""Evaluate ClaimTrace against frozen labels, with resumable evidence and offline replay."""

from __future__ import annotations

import argparse
import json
import math
import platform
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.contract import write_evidence
from backend.evidence import DISCOVERY_SOURCES
from backend.inputs import parse_issue
from benchmarks.dataset import (
    REAL_DATASET, ROOT, STATUSES, canonical_url, lf_sha, load_dataset, sha
)
from benchmarks.reporting import (
    markdown,
    metrics,
    summarize,
    validate_result,
)
from benchmarks.snapshots import normalize, read_snapshot, redact, save_snapshot, utc
from engine.classifier import classify_if_complete
from engine.schema import validate_evidence

FIXTURE_NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
CASES_DIR = ROOT / "cases"

PROBLEMS = {
    "operational_failure",
    "invalid_evidence",
    "invalid_input",
    "not_run",
    "evaluation_error",
    "control_failure",
    "snapshot_error",
}


def expected_status_from_fixture_name(name: str) -> str:
    prefix = name.split("_", 1)[0]
    if prefix in STATUSES:
        return prefix
    raise ValueError(f"cannot infer expected status from fixture filename: {name}")


def compute_metrics(expected: list[str], predicted: list[str]) -> dict[str, Any]:
    """Compatibility API for callers with status pairs only."""
    if len(expected) != len(predicted):
        raise ValueError("expected and predicted lengths must match")

    if any(v not in STATUSES for v in [*expected, *predicted]):
        raise ValueError("Invalid status")

    result = metrics([
        dict(expected=e, predicted=p, correct=e == p)
        for e, p in zip(expected, predicted)
    ])

    for key in ("accuracy", "false_available_rate"):
        result[key] = result[key] or 0.0

    return result


def _retrieve(slug: str, number: int) -> dict:
    from backend.retriever import retrieve_evidence
    return retrieve_evidence(slug, number)


def _git(*args):
    try:
        return subprocess.check_output(
            ["git", *args],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _cases(mode, dataset):
    if mode == "real":
        return load_dataset(dataset)

    rows = []
    hashes = {}
    lf_hashes = {}

    for path in sorted(CASES_DIR.glob("*.json")):
        data = path.read_bytes()
        hashes[path.name] = sha(data)
        lf_hashes[path.name] = lf_sha(data)

        rows.append({
            "case_id": path.stem,
            "scenario": path.stem,
            "fixture": data,
            "expected_status": expected_status_from_fixture_name(path.name),
            "label_status": "fixture",
        })

    if not rows:
        raise ValueError("No fixtures")

    return rows, {
        "cases": len(rows),
        "sha256": sha(json.dumps(hashes, sort_keys=True).encode()),
        "sha256_lf": sha(json.dumps(lf_hashes, sort_keys=True).encode()),
        "file_sha256": hashes,
    }


def _row(item, index, seen, fixture):
    if not isinstance(item, dict):
        item = {}

    try:
        url = canonical_url(item.get("url"))
    except ValueError:
        url = None

    default = "case_" + sha(url.lower().encode())[:16] if url else f"row_{index}"
    cid = item.get("case_id", default)
    label = item.get("expected_status")

    valid = (
        isinstance(cid, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", cid)
        and not re.fullmatch(r"invalid_\d+|con|prn|aux|nul|com\d|lpt\d", cid, re.I)
        and cid.lower() not in seen
        and label in STATUSES
        and redact(cid) == cid
        and not (
            not fixture
            and (CASES_DIR / (cid + ".json")).is_file()
        )
        and (fixture or (url and url.lower() not in seen))
    )

    if not valid:
        cid = f"invalid_{index}"

    seen.add(cid.lower())

    if url:
        seen.add(url.lower())

    return redact(dict(
        case_id=cid,
        url=url,
        expected=label if label in STATUSES else None,
        predicted=None,
        source=f"fixture:{cid}.json" if fixture else "real",
        scenario=str(item.get("scenario", "")),
        notes=str(item.get("notes", "")),
        label_status=str(item.get("label_status", "unverified")),
        **{key: item.get(key) if isinstance(item.get(key), str) else None
           for key in ("split", "observed_at", "verification_status", "review_id", "reviewed_at")},
        retrieved_at=None,
        classified_at=None,
        classification_clock=None,
        retrieval_status="not_run",
        attempted=False,
        reasons=[],
        errors=[] if valid else [{"error": "InvalidCase"}],
        evidence_urls=[],
        signal_kinds=[],
        next_action=None,
        comment_count=None,
        pr_count=None,
        review_count=None,
        issue_state=None,
        assignees=[],
        pr_discovery_scope=[],
        verified_discussions=[],
        diagnostic="not_run" if valid else "invalid_input",
        correct=False,
        eligible=False,
        adjudicated=False,
        source_snapshot_sha256=None,
        snapshot_normalized=False,
        snapshot_sha256=None,
    ))


def _cached_rows(prior, info, rows, fixture):
    """Bind snapshots to their actual scoring inputs, including the v1 catalog."""
    original = prior["dataset"]
    digest = original.get("sha256_lf", original["sha256"])
    same_input = digest in (info["sha256"], info["sha256_lf"])
    assets = info.get("asset_sha256_lf")
    if assets:
        prior_assets = original.get("asset_sha256_lf", original.get("asset_sha256"))
        if prior_assets not in (assets, info["asset_sha256"]):
            raise ValueError("Frozen catalog mismatch")
    # An explicitly selected, verified split may be replayed from its parent
    # artifact without scoring the other split or collecting fresh evidence.
    subset = (assets and digest == assets["real_dataset"]
              and info["sha256_lf"] in (assets["real_dataset_dev"], assets["real_dataset_holdout"]))
    if not (same_input or subset):
        raise ValueError("Frozen dataset mismatch")
    cached = {row["case_id"]: row for row in prior["rows"]}
    if (len(cached) != len(prior["rows"]) or len(cached) != original["cases"]
            or (subset and len(cached) != sum(sum(group.values()) for group in info["split_counts"].values()))
            or (same_input and len(cached) != len(rows))):
        raise ValueError("Invalid cached case inventory")
    fields = ("expected", "scenario", "notes", "label_status", "split", "observed_at", "verification_status",
              "review_id", "reviewed_at")
    for row in rows:
        old = cached.get(row["case_id"])
        if (old is None or any(old.get(k) != row[k] for k in fields)
                or (not fixture and old["url"] != row["url"])):
            raise ValueError("Case identity mismatch")
    return cached


def _independent_review(row):
    """Require a traceable human attestation, never infer one from a status match."""
    if (row["label_status"] not in ("verified", "adjudicated")
            or row["verification_status"] != "independent_human"
            or not isinstance(row["review_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", row["review_id"])):
        return False
    try:
        reviewed = datetime.fromisoformat(row["reviewed_at"])
        return reviewed.tzinfo is not None and reviewed <= datetime.fromisoformat(row["classification_clock"])
    except (TypeError, ValueError):
        return False


def _missing_root(original, url, clock):
    """A projected-away record or a preflight failure cannot prove a missing issue."""
    if ("issue" not in original or original["issue"] is not None
            or any(original.get(k) != [] for k in ("comments", "pull_requests", "reviews", "pr_discovery_scope"))
            or original.get("verified_discussions", []) != [] or original.get("timeline", []) != []):
        return False
    if "repository" in original:
        if not url:
            return False
        owner, repo, _ = parse_issue(url)
        slug = f"{owner}/{repo}".lower()
        repository = original["repository"]
        if isinstance(repository, dict):
            if f"{repository.get('owner', owner)}/{repository.get('name', repo)}".lower() != slug:
                return False
            repository = repository.get("full_name")
        if not isinstance(repository, str) or repository.lower() != slug:
            return False
    try:
        captured = datetime.fromisoformat(original.get("fetched_at"))
        return captured.tzinfo is not None and (clock is None or abs(clock - captured) <= timedelta(minutes=5))
    except (TypeError, ValueError, OverflowError):
        return False


def _prepare_snapshot(original, *, url=None, clock=None):
    """Projection must never repair bad metadata into an apparently complete case."""
    data = normalize(original)
    if (data.get("retrieval_status") == "failed" and any(
            e.get("source") == "issue" and e.get("status") == 404 for e in data.get("errors", []))):
        if not _missing_root(original, url, clock):
            data["errors"].append({"source": "evidence", "error": "InvalidFailureEnvelope"})
    if data.get("retrieval_status") == "complete":
        try:
            validate_evidence(original)
        except ValueError:
            try:
                validate_evidence(data)
            except ValueError:
                pass  # Still invalid, e.g. the intentional invalid-state control.
            else:
                data["errors"] = [{"source": "evidence", "error": "InvalidBeforeNormalization"}]
    return data


def _score(row, data, clock, fixture, *, original=None):
    status = data.get("retrieval_status")
    issue = data.get("issue") or {}

    if not isinstance(issue, dict):
        issue = {}

    row.update(
        retrieval_status=status if status in ("complete", "partial", "failed") else "invalid",
        errors=data.get("errors", []),
        issue_state=issue.get("state"),
        assignees=issue.get("assignees", []),
        pr_discovery_scope=data.get("pr_discovery_scope", []),
        verified_discussions=data.get("verified_discussions", []),
        classification_clock=clock.isoformat(),
    )

    for key, name in (
        ("comments", "comment"),
        ("pull_requests", "pr"),
        ("reviews", "review"),
    ):
        if isinstance(data.get(key), list):
            row[name + "_count"] = len(data[key])

    if fixture:
        row["url"] = issue.get("html_url")

    try:
        validate_evidence(data, now=clock)
        scope = data.get("pr_discovery_scope")

        valid = (
            fixture
            or (
                issue["html_url"].lower() == row["url"].lower()
                and issue["number"] == parse_issue(row["url"])[2]
                and isinstance(data.get("reviews"), list)
                and isinstance(scope, list)
                and all(s in scope for s in DISCOVERY_SOURCES)
            )
        )

    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        valid = False

    if not fixture and status == "complete" and (not valid or row["errors"]):
        row["errors"] = list(row["errors"])
        row["errors"].append({
            "source": "evidence",
            "error": "InvalidCompleteEnvelope",
        })
        data = {**data, "retrieval_status": "partial"}

    fixture_control = fixture and row["case_id"] in ("gray_invalid_schema", "gray_retrieval_failed")
    control = (
        not fixture
        and row["scenario"] == "nonexistent_issue_404"
        and row["expected"] == "gray"
    )
    # Complete evidence is still complete if the classifier crashes. Such a
    # row must remain in the denominator and is never credited as a match.
    row["eligible"] = bool(valid and status == "complete" and not row["errors"]
                           and not control and not fixture_control)
    row["adjudicated"] = row["eligible"] and not fixture and _independent_review(row)
    result = classify_if_complete(data, now=clock, raise_on_error=True)
    if (result["status"] == "green" and original is not None and original != data
            and classify_if_complete(original, now=clock, raise_on_error=True)["status"] != "green"):
        # Redaction can consume part of an offer. Keep the unfiltered decision
        # in memory only and persist the abstention so replay stays conservative.
        status = "partial"
        data.update(retrieval_status=status, errors=[{"source": "evidence", "error": "RedactionChangedAvailability"}])
        row.update(retrieval_status=status, errors=data["errors"], eligible=False, adjudicated=False)
        result = classify_if_complete(data, now=clock, raise_on_error=True)
    prediction = result["status"]

    if prediction not in STATUSES:
        raise ValueError("Invalid classifier response")

    row.update(
        predicted=prediction,
        classified_at=utc(),
        reasons=result["reasons"],
        evidence_urls=result["evidence_urls"],
        signal_kinds=[s["kind"] for s in result["signals"]],
        next_action=result["next_action"],
    )

    if fixture_control:
        if row["case_id"] == "gray_invalid_schema":
            passed = (not valid and status == "complete" and not row["errors"]
                      and issue.get("state") == "weird")
        else:
            passed = valid and status == "failed" and bool(row["errors"])

        row["diagnostic"] = (
            "fixture_control"
            if passed and prediction == "gray"
            else "control_failure"
        )
        row["correct"] = row["diagnostic"] == "fixture_control"

    elif (
        control
        and status == "failed"
        and data.get("issue") is None
        and not any(data.get(k) for k in ("comments", "pull_requests", "reviews"))
        and len(row["errors"]) == 1
        and row["errors"][0].get("source") == "issue"
        and row["errors"][0].get("status") == 404
        and row["errors"][0].get("error") == "HTTPStatusError"
    ):
        row["correct"] = prediction == "gray"
        row["diagnostic"] = (
            "expected_404" if row["correct"] else "control_failure"
        )

    elif status in ("partial", "failed"):
        row["diagnostic"] = "operational_failure"

    elif not valid or row["errors"]:
        row["diagnostic"] = "invalid_evidence"
        row["eligible"] = False
        row["adjudicated"] = False

    elif control:
        row["diagnostic"] = "control_failure"

    else:
        row["correct"] = prediction == row["expected"]

        if row["label_status"] == "wrong_label":
            row["diagnostic"] = "wrong_label"

        elif row["label_status"] in ("changed", "drift"):
            row["diagnostic"] = "changed_label"

        elif fixture or row["adjudicated"]:
            row["diagnostic"] = (
                "correct" if row["correct"]
                else "classification_disagreement"
            )

        else:
            row["diagnostic"] = (
                "unverified_match" if row["correct"]
                else "unverified_disagreement"
            )


def _failure(row, diagnostic, code):
    row.update(
        diagnostic=diagnostic,
        correct=False,
    )
    row["errors"].append({
        "source": "evaluation",
        "error": code,
    })


def _evaluate(
    mode,
    dataset,
    delay,
    now,
    section,
    directory=None,
    previous=None,
    resume=False,
    checkpoint=lambda: None,
    budget=None,
):
    cases, info = _cases(mode, dataset)
    seen = set()
    fixture = mode == "fixtures"

    rows = [
        _row(case, i, seen, fixture)
        for i, case in enumerate(cases, 1)
    ]

    section.update(dataset=info, rows=rows)
    section["label_source"] = (
        "synthetic expectations" if fixture
        else "v1 candidate labels" if info.get("split_verified")
        else "custom labels (see row provenance)"
    )
    cached = {}

    if previous is not None:
        source, prior = previous
        cached = _cached_rows(prior, info, rows, fixture)

    checkpoint()

    for i, (item, row) in enumerate(zip(cases, rows)):
        if row["diagnostic"] != "not_run":
            continue

        cid = row["case_id"]
        old = cached.get(cid)
        use_cache = previous is not None and (not resume or old["diagnostic"] not in PROBLEMS)
        reading_snapshot = use_cache

        try:
            if use_cache:
                attempted = old.get("attempted", old["retrieved_at"] is not None)
                if type(attempted) is not bool:
                    raise ValueError("Invalid attempt flag")
                row["attempted"] = attempted
                if old["diagnostic"] == "not_run" and not old.get("snapshot_sha256"):
                    continue
                if not attempted or old["diagnostic"] == "not_run":
                    raise ValueError("Inconsistent cached attempt")
                if not old.get("snapshot_sha256"):
                    _failure(row, "snapshot_error", "MissingSnapshot")
                    continue

                original = read_snapshot(source, cid, old["snapshot_sha256"])
                row["source_snapshot_sha256"] = old["snapshot_sha256"]
                clock = datetime.fromisoformat(old["classification_clock"])
                if clock.tzinfo is None or (fixture and clock != now):
                    raise ValueError("Invalid classification clock")

            elif fixture:
                row["attempted"] = True
                original = json.loads(item["fixture"])
                row["retrieved_at"] = utc()
                clock = now

            else:
                if budget:
                    try:
                        budget.before_case()
                    except Exception:
                        _failure(
                            row,
                            "operational_failure",
                            "QuotaCheckFailed",
                        )
                        break

                owner, repo, number = parse_issue(row["url"])

                row["attempted"] = True
                try:
                    original = _retrieve(f"{owner}/{repo}", number)
                except Exception as error:
                    original = {
                        "retrieval_status": "failed",
                        "errors": [{
                            "source": "retrieval",
                            "error": type(error).__name__,
                        }],
                    }

                clock = datetime.now(timezone.utc)

            data = _prepare_snapshot(original, url=row["url"], clock=clock)
            if use_cache:
                row["snapshot_normalized"] = data != original
                if fixture and data != _prepare_snapshot(json.loads(item["fixture"]), clock=now):
                    raise ValueError("Snapshot differs from frozen fixture")
                retrieved = datetime.fromisoformat(old["retrieved_at"])
                if (retrieved.tzinfo is None or ("fetched_at" in data and (
                        data["fetched_at"] != old["retrieved_at"]
                        or (not fixture and abs(clock - retrieved) > timedelta(minutes=5))))):
                    raise ValueError("Snapshot timestamp mismatch")
                row["retrieved_at"] = old["retrieved_at"]
                reading_snapshot = False
            elif not fixture:
                row["retrieved_at"] = data.get("fetched_at") or utc()

            try:
                _score(row, data, clock, fixture, original=original)
            finally:
                # Preserve sanitized evidence even if classification raised.
                if directory:
                    row["snapshot_sha256"] = save_snapshot(directory, cid, data)

        except Exception as error:
            _failure(
                row,
                "snapshot_error" if reading_snapshot else "evaluation_error",
                type(error).__name__,
            )

        checkpoint()

        if not fixture and not use_cache:
            if any(
                e.get("error") in (
                    "GitHubRateLimitError",
                    "MissingVerifiedLinkCoverage",
                )
                or e.get("status") in (401, 429)
                for e in row["errors"]
            ):
                break

            if delay > 0 and i + 1 < len(rows):
                time.sleep(delay)

    return summarize(rows), rows


def evaluate_fixtures(now: datetime = FIXTURE_NOW):
    return _evaluate("fixtures", None, 0, now, {})


def evaluate_real(
    dataset_path: Path = REAL_DATASET,
    delay_seconds: float = 2.2,
):
    return _evaluate("real", Path(dataset_path), delay_seconds, None, {})


class TimelineBudget:
    """Check anonymous REST capacity in addition to per-request limits."""

    def __init__(self, max_wait):
        self.remaining = 0
        self.wait = max_wait

    def before_case(self):
        waited = False
        while self.remaining <= 1:
            import httpx

            response = httpx.get(
                "https://api.github.com/rate_limit",
                timeout=15,
            )
            response.raise_for_status()

            quota = response.json()["resources"]["core"]
            self.remaining = quota["remaining"]
            if type(self.remaining) is not int or self.remaining < 0 or type(quota["reset"]) is not int:
                raise ValueError("Invalid timeline quota")

            if self.remaining <= 1:
                pause = max(1, quota["reset"] - time.time() + 2)

                if waited or pause > self.wait:
                    raise RuntimeError("Insufficient timeline quota")

                self.wait -= pause
                time.sleep(pause)
                waited = True

        self.remaining -= 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate ClaimTrace classifier."
    )

    parser.add_argument("--fixtures", action="store_true", help="Run fixture cases")
    parser.add_argument("--real", action="store_true", help="Run labeled real issues")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    parser.add_argument("--delay", type=float, default=2.2)
    parser.add_argument("--dataset", type=Path, default=REAL_DATASET)
    parser.add_argument("--output-dir", type=Path, default=Path("evaluation-output"))
    parser.add_argument("--max-wait", type=int, default=0)

    group = parser.add_mutually_exclusive_group()
    group.add_argument("--replay", type=Path, help="Offline: rescore saved snapshots at their original clocks.")
    group.add_argument("--resume", type=Path, help="May contact GitHub: retry failed or unfinished retrievals.")

    args = parser.parse_args(argv)

    if (
        not math.isfinite(args.delay)
        or args.delay < 0
        or not 0 <= args.max_wait <= 7200
    ):
        parser.error("Invalid delay or wait budget")

    modes = (
        (["fixtures"] if args.fixtures or not args.real else [])
        + (["real"] if args.real else [])
    )

    directory = args.output_dir
    prior_dir = args.replay or args.resume

    if prior_dir and directory.resolve().is_relative_to(prior_dir.resolve()):
        parser.error("Use a new output directory for replay or resume")
    outputs = ("evaluation_report.json", "evaluation_report.md", "evaluation_report.md.tmp", "snapshots")
    if any((directory / name).exists() or (directory / name).is_symlink() for name in outputs):
        parser.error("Use a new output directory to preserve existing evidence")
    directory.mkdir(parents=True, exist_ok=True)

    heads = _git("rev-parse", "--git-path", "MERGE_HEAD")
    merge_path = ROOT / heads if heads else None

    report = dict(
        timestamp=utc(),
        status="running",
        errors=[],
        python_version=platform.python_version(),
        commit_sha=_git("rev-parse", "HEAD") or "unknown",
        merge_heads=(
            merge_path.read_text().splitlines()
            if merge_path and merge_path.is_file()
            else []
        ),
        dirty=bool(_git("status", "--porcelain")),
        code_sha256={
            str(path.relative_to(ROOT.parent).as_posix()): sha(path.read_bytes())
            for folder in ("benchmarks", "backend", "engine")
            for path in sorted((ROOT.parent / folder).glob("*.py"))
        },
        config=dict(
            modes=modes,
            delay=args.delay,
            max_wait=args.max_wait,
            fixture_clock=FIXTURE_NOW.isoformat(),
            operation=(
                "replay" if args.replay
                else "resume" if args.resume
                else "evaluate"
            ),
        ),
    )

    def checkpoint():
        for name in modes:
            if name in report:
                section = report[name]
                section["metrics"] = summarize(section["rows"])

        write_evidence(
            report,
            directory / "evaluation_report.json",
        )

        temp = directory / "evaluation_report.md.tmp"
        temp.write_text(markdown(report), encoding="utf-8", newline="\n")
        temp.replace(directory / "evaluation_report.md")

    code = 0
    prior_bytes = None

    for mode in modes:
        section = report[mode] = {
            "dataset": {}, "rows": [], "label_source": "unavailable",
            "evidence_source": (
                "controlled fixtures" if mode == "fixtures"
                else "historical snapshots (offline)" if args.replay
                else "resume (may mix snapshots and live retrieval)" if args.resume
                else "live retrieval"
            ),
        }

        try:
            previous = None

            if prior_dir:
                # Bind both cohorts to one immutable copy of the source report.
                if prior_bytes is None:
                    prior_bytes = (prior_dir / "evaluation_report.json").read_bytes()
                    report["source_report_sha256"] = sha(prior_bytes)
                old = json.loads(prior_bytes)

                if not isinstance(old, dict) or not isinstance(old.get(mode), dict):
                    raise ValueError("Required source report section is missing")
                previous = prior_dir, old[mode]

            budget = (
                TimelineBudget(args.max_wait)
                if args.max_wait and not args.replay and mode == "real"
                else None
            )

            section["metrics"], _ = _evaluate(
                mode,
                args.dataset,
                args.delay,
                FIXTURE_NOW,
                section,
                directory,
                previous,
                bool(args.resume),
                checkpoint,
                budget,
            )

            # Validate the complete metrics structure before pass/fail checks.
            validate_result(section["metrics"])

            failed = [row for row in section["rows"]
                      if row["diagnostic"] in PROBLEMS or (mode == "fixtures" and not row["correct"])]
            if failed:
                code = 1
                first = failed[0]
                cause = next(iter(first["errors"]), {})
                detail = " ".join(str(cause[k]) for k in ("source", "error", "status") if k in cause)
                report["errors"].append(
                    f"{mode} has {len(failed)} failed or unfinished cases; "
                    f"first: {first['case_id']} ({first['diagnostic']}) {detail}".rstrip()
                )

        except KeyboardInterrupt:
            report["errors"].append(f"{mode} interrupted")
            code = 130
            break

        except Exception as exc:
            report["errors"].append(
                f"{mode} input or execution failure ({type(exc).__name__})"
            )
            code = 1

    report.update(
        status=(
            "interrupted" if code == 130
            else "incomplete" if code
            else "completed"
        ),
        finished_at=utc(),
    )

    checkpoint()

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for mode in modes:
            if mode in report:
                print(
                    mode.upper(),
                    json.dumps(report[mode]["metrics"], indent=2),
                )

        print(report["status"], *report["errors"])

    return code


if __name__ == "__main__":
    raise SystemExit(main())
