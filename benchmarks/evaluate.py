"""Evaluate classifier accuracy and false-available rate."""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.classifier import classify_if_complete

FIXTURE_NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)

CASES_DIR = Path(__file__).resolve().parent / "cases"
REAL_DATASET = Path(__file__).resolve().parent / "real_dataset.json"

STATUSES = ("green", "yellow", "red", "gray")


def expected_status_from_fixture_name(name: str) -> str:
    prefix = name.split("_", 1)[0]
    if prefix in STATUSES:
        return prefix
    raise ValueError(f"cannot infer expected status from fixture filename: {name}")


def compute_metrics(expected: list[str], predicted: list[str]) -> dict[str, Any]:
    if len(expected) != len(predicted):
        raise ValueError("expected and predicted lengths must match")
    total = len(expected)
    correct = sum(e == p for e, p in zip(expected, predicted))
    accuracy = (correct / total) if total else 0.0

    not_green = [(e, p) for e, p in zip(expected, predicted) if e != "green"]
    false_available = sum(1 for _, p in not_green if p == "green")
    false_available_rate = (false_available / len(not_green)) if not_green else 0.0

    matrix = {e: {p: 0 for p in STATUSES} for e in STATUSES}
    for e, p in zip(expected, predicted):
        if e in matrix and p in matrix[e]:
            matrix[e][p] += 1

    return {
        "total": total,
        "correct": correct,
        "accuracy": round(accuracy, 4),
        "expected_not_green": len(not_green),
        "false_available_count": false_available,
        "false_available_rate": round(false_available_rate, 4),
        "confusion_matrix": matrix,
    }


def evaluate_fixtures(now: datetime = FIXTURE_NOW) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cases = sorted(CASES_DIR.glob("*.json"))
    expected: list[str] = []
    predicted: list[str] = []
    rows: list[dict[str, Any]] = []

    for path in cases:
        evidence = json.loads(path.read_text(encoding="utf-8"))
        result = classify_if_complete(evidence, now=now)
        exp = expected_status_from_fixture_name(path.name)
        pred = result["status"]
        expected.append(exp)
        predicted.append(pred)
        rows.append({
            "source": f"fixture:{path.name}",
            "expected": exp,
            "predicted": pred,
            "correct": exp == pred,
            "reasons": result.get("reasons", []),
        })

    return compute_metrics(expected, predicted), rows


def _retrieve(slug: str, number: int) -> dict:
    from backend.retriever import retrieve_evidence
    return retrieve_evidence(slug, number)


def evaluate_real(
    dataset_path: Path = REAL_DATASET,
    delay_seconds: float = 2.2,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from backend.inputs import parse_issue

    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    expected: list[str] = []
    predicted: list[str] = []
    rows: list[dict[str, Any]] = []

    for idx, item in enumerate(raw):
        url = item["url"]
        exp = item["expected_status"]
        try:
            owner, repo, number = parse_issue(url)
            evidence = _retrieve(f"{owner}/{repo}", int(number))
            result = classify_if_complete(evidence)
            pred = result["status"]
            reasons = result.get("reasons", [])
        except Exception as exc:
            pred = "gray"
            reasons = [f"evaluation error: {exc}"]

        expected.append(exp)
        predicted.append(pred)
        rows.append({
            "url": url,
            "scenario": item.get("scenario", ""),
            "expected": exp,
            "predicted": pred,
            "correct": exp == pred,
            "reasons": reasons,
        })

        # Respect GitHub Search API limit (30 requests/minute)
        if delay_seconds > 0 and idx < len(raw) - 1:
            time.sleep(delay_seconds)

    return compute_metrics(expected, predicted), rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate ClaimTrace classifier.")
    parser.add_argument("--fixtures", action="store_true", help="Run fixture cases")
    parser.add_argument("--real", action="store_true", help="Run labeled real issues")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    parser.add_argument("--delay", type=float, default=2.2, help="Seconds between real fetches")
    args = parser.parse_args(argv)

    run_fixtures = args.fixtures or not args.real
    run_real = args.real

    output: dict[str, Any] = {}

    if run_fixtures:
        metrics, rows = evaluate_fixtures()
        output["fixtures"] = {"metrics": metrics, "rows": rows}
        if not args.json:
            print("FIXTURES:")
            print(json.dumps(metrics, indent=2))

    if run_real:
        metrics, rows = evaluate_real(delay_seconds=args.delay)
        output["real"] = {"metrics": metrics, "rows": rows}
        if not args.json:
            print("REAL ISSUES:")
            print(json.dumps(metrics, indent=2))

    if args.json:
        print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
