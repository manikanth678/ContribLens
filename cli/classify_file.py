"""Classify one saved JSON file without network access."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cli.output import print_result
from engine.classifier import classify_if_complete
from engine.schema import parse_iso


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
    except (OSError, ValueError, RecursionError):
        print("Cannot read evidence as UTF-8 JSON.", file=sys.stderr)
        return 1

    try:
        clock = parse_iso(args.now) if args.now is not None else None
    except (ValueError, OverflowError):
        parser.error("Expected an ISO-8601 --now timestamp with a time zone")

    return print_result(evidence, classify_if_complete(evidence, now=clock), as_json=args.json)


if __name__ == "__main__":
    raise SystemExit(main())
