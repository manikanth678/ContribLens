```python
"""Evaluate ClaimTrace against frozen labels, with resumable evidence and offline replay."""

from __future__ import annotations

import argparse
import json
import math
import platform
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.contract import write_evidence
from backend.evidence import DISCOVERY_SOURCES
from backend.inputs import parse_issue
from benchmarks.dataset import (
    REAL_DATASET, ROOT, STATUSES, canonical_url, load_dataset, sha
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

    for path in sorted(CASES_DIR.glob("*.json")):
        data = path.read_bytes()
        hashes[path.name] = sha(data)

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
        split=item.get("split"),
        observed_at=item.get("observed_at"),
        verification_status=item.get("verification_status"),
        retrieved_at=None,
        classified_at=None,
        classification_clock=None,
        retrieval_status="not_run",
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
        diagnostic="not_run" if valid else "invalid_input",
        correct=False,
        eligible=False,
        adjudicated=False,
        snapshot_sha256=None,
    ))


def _score(row, data, clock, fixture):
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
        validate_evidence(data)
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

    result = classify_if_complete(data, now=clock)
    prediction = result["status"]

    if prediction not in STATUSES:
        raise ValueError("Invalid classifier response")

    row.update(
        predicted=prediction,
        classified_at=utc(),
        classification_clock=clock.isoformat(),
        reasons=result["reasons"],
        evidence_urls=result["evidence_urls"],
        signal_kinds=[s["kind"] for s in result["signals"]],
        next_action=result["next_action"],
    )

    control = (
        row["scenario"] == "nonexistent_issue_404"
        and row["expected"] == "gray"
    )

    if fixture and row["case_id"] in (
        "gray_invalid_schema",
        "gray_retrieval_failed",
    ):
        passed = (
            not valid
            if row["case_id"] == "gray_invalid_schema"
            else status == "failed"
        )

        row["diagnostic"] = (
            "fixture_control"
            if passed and prediction == "gray"
            else "control_failure"
        )
        row["correct"] = row["diagnostic"] == "fixture_control"

    elif (
        control
        and status == "failed"
        and not issue
        and any(
            e.get("source") == "issue" and e.get("status") == 404
            for e in row["errors"]
        )
    ):
        row["correct"] = prediction == "gray"
        row["diagnostic"] = (
            "expected_404" if row["correct"] else "control_failure"
        )

    elif status in ("partial", "failed"):
        row["diagnostic"] = "operational_failure"

    elif (
        not valid
        or row["errors"]
        or any(
            r.startswith("Evidence is invalid")
            for r in result["reasons"]
        )
    ):
        row["diagnostic"] = "invalid_evidence"

    elif control:
        row["diagnostic"] = "control_failure"

    else:
        row["eligible"] = True
        row["correct"] = prediction == row["expected"]
        row["adjudicated"] = (
            fixture
            or row["label_status"] in ("verified", "adjudicated")
        )

        if row["label_status"] == "wrong_label":
            row["diagnostic"] = "wrong_label"

        elif row["label_status"] in ("changed", "drift"):
            row["diagnostic"] = "changed_label"

        elif row["adjudicated"]:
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
        eligible=False,
        adjudicated=False,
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
    cached = {}

    if previous:
        source, prior = previous
        digest = "sha256_lf" if "sha256_lf" in info else "sha256"

        if prior["dataset"].get(digest) != info[digest]:
            raise ValueError("Frozen dataset mismatch")

        cached = {
            r["case_id"]: r
            for r in prior["rows"]
        }

    checkpoint()

    for i, (item, row) in enumerate(zip(cases, rows)):
        if row["diagnostic"] != "not_run":
            continue

        cid = row["case_id"]
        old = cached.get(cid)
        use_cache = False

        try:
            use_cache = (
                previous
                and (
                    not resume
                    or old and old["diagnostic"] not in PROBLEMS
                )
            )

            if use_cache:
                if not old or not old.get("snapshot_sha256"):
                    _failure(row, "snapshot_error", "MissingSnapshot")
                    continue

                if (
                    old["expected"] != row["expected"]
                    or (
                        not fixture
                        and old["url"] != row["url"]
                    )
                ):
                    raise ValueError("Case identity mismatch")

                data = normalize(
                    read_snapshot(source, cid, old["snapshot_sha256"])
                )
                clock = datetime.fromisoformat(
                    old["classification_clock"]
                )
                row["retrieved_at"] = old["retrieved_at"]

            elif fixture:
                data = normalize(json.loads(item["fixture"]))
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

                try:
                    data = normalize(
                        _retrieve(f"{owner}/{repo}", number)
                    )
                except Exception as error:
                    data = {
                        "retrieval_status": "failed",
                        "errors": [{
                            "source": "retrieval",
                            "error": type(error).__name__,
                        }],
                    }

                row["retrieved_at"] = data.get("fetched_at") or utc()
                clock = datetime.now(timezone.utc)

            if directory:
                row["snapshot_sha256"] = save_snapshot(
                    directory, cid, data
                )

            _score(row, data, clock, fixture)

        except Exception as error:
            _failure(
                row,
                "snapshot_error" if use_cache else "evaluation_error",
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
        if self.remaining <= 1:
            import httpx

            response = httpx.get(
                "https://api.github.com/rate_limit",
                timeout=15,
            )
            response.raise_for_status()

            quota = response.json()["resources"]["core"]
            self.remaining = quota["remaining"]

            if self.remaining <= 1:
                pause = max(1, quota["reset"] - time.time() + 2)

                if pause > self.wait:
                    raise RuntimeError("Insufficient timeline quota")

                self.wait -= pause
                time.sleep(pause)
                self.remaining = 1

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
    group.add_argument("--replay", type=Path)
    group.add_argument("--resume", type=Path)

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
    directory.mkdir(parents=True, exist_ok=True)

    prior_dir = args.replay or args.resume

    if prior_dir and prior_dir.resolve() == directory.resolve():
        parser.error("Use a new output directory for replay or resume")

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
        temp.write_text(markdown(report), encoding="utf-8")
        temp.replace(directory / "evaluation_report.md")

    code = 0

    for mode in modes:
        section = report[mode] = dict(dataset={}, rows=[])

        try:
            previous = None

            if prior_dir:
                prior_bytes = (
                    prior_dir / "evaluation_report.json"
                ).read_bytes()

                report["source_report_sha256"] = sha(prior_bytes)
                old = json.loads(prior_bytes)

                if (
                    not args.resume
                    and mode == "fixtures"
                    and mode not in old
                ):
                    old = None

                if old is not None:
                    previous = prior_dir, old[mode]

            budget = (
                TimelineBudget(args.max_wait)
                if args.max_wait
                else None
            )

            _evaluate(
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

            if any(
                row["diagnostic"] in PROBLEMS
                for row in section["rows"]
            ):
                code = 1
                report["errors"].append(
                    f"{mode} has failed or unfinished cases"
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
```
