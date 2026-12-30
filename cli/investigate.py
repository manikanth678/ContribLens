"""Investigate a public GitHub issue end-to-end."""

from __future__ import annotations

import argparse
import sys

from backend.inputs import parse_issue
from cli.output import print_result
from engine.classifier import classify_if_complete


def parse_issue_url(url: str) -> tuple[str, int]:
    """Adapter around backend.inputs.parse_issue returning (owner/repo, number)."""
    try:
        owner, repo, number = parse_issue(url)
    except ValueError:
        raise ValueError("invalid GitHub issue URL") from None
    return f"{owner}/{repo}", int(number)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Investigate a public GitHub issue and classify it."
    )
    parser.add_argument("url", help="Full GitHub issue URL")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print raw result JSON instead of a report.",
    )
    args = parser.parse_args(argv)

    try:
        slug, number = parse_issue_url(args.url)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        from backend.retriever import retrieve_evidence
    except ImportError:
        print("error: unable to load the GitHub retriever", file=sys.stderr)
        return 1

    try:
        evidence = retrieve_evidence(slug, number)
    except Exception:
        print("error: unexpected retrieval failure", file=sys.stderr)
        return 1

    return print_result(evidence, classify_if_complete(evidence), as_json=args.json)


if __name__ == "__main__":
    raise SystemExit(main())
