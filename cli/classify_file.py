"""Temporary CLI to classify a single evidence JSON file."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from engine import classify_issue
from engine.explainer import explain


def _parse_now(value: str | None) -> datetime | None:
    if value is None:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Classify a ClaimTrace evidence JSON file."
    )
    parser.add_argument("path", type=Path, help="Path to evidence JSON file")
    parser.add_argument("--json", action="store_true", help="Print raw JSON result")
    parser.add_argument(
        "--now",
        help=(
            "Fixed reference time (ISO-8601 UTC) for reproducible classification. "
            "Defaults to the current UTC time."
        ),
    )
    args = parser.parse_args(argv)

    try:
        evidence = json.loads(args.path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"File not found: {args.path}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON in {args.path}: {exc}", file=sys.stderr)
        return 1

    result = classify_issue(evidence, now=_parse_now(args.now))

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(explain(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
