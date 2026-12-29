"""Investigate a public GitHub issue end-to-end."""

from __future__ import annotations

import argparse
import json
import sys

from backend.inputs import parse_issue
from engine.classifier import classify_if_complete

STATUS_EMOJI = {"green": "🟢", "yellow": "🟡", "red": "🔴", "gray": "⚪"}
STATUS_LABEL = {
    "green": "Available",
    "yellow": "Caution",
    "red": "Taken",
    "gray": "Unknown",
}


def parse_issue_url(url: str) -> tuple[str, int]:
    """Adapter around backend.inputs.parse_issue returning (owner/repo, number)."""
    try:
        owner, repo, number = parse_issue(url)
    except ValueError:
        raise ValueError("invalid GitHub issue URL") from None
    return f"{owner}/{repo}", int(number)


def _format_human(result: dict) -> str:
    lines = [
        f"{STATUS_EMOJI.get(result['status'], '?')} "
        f"{STATUS_LABEL.get(result['status'], result['status']).upper()} "
        f"({result['status']})",
        "",
        "Reasons:",
    ]
    for r in result.get("reasons", []):
        lines.append(f"  - {r}")
    urls = result.get("evidence_urls", [])
    if urls:
        lines.append("")
        lines.append("Evidence URLs:")
        for u in urls:
            lines.append(f"  - {u}")
    lines.append("")
    lines.append(f"Next action: {result.get('next_action', '')}")
    # Public comments must not inject new log lines or terminal controls.
    return "\n".join("".join(c if c.isprintable() else " " for c in line) for line in lines)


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
        print(
            "error: backend.retriever.retrieve_evidence is not available yet. "
            "Coordinate with Person A on the evidence retrieval module.",
            file=sys.stderr,
        )
        return 1

    try:
        evidence = retrieve_evidence(slug, number)
    except Exception:
        print("error: unexpected retrieval failure", file=sys.stderr)
        return 1

    result = classify_if_complete(evidence)
    if evidence["retrieval_status"] != "complete":
        for error in evidence["errors"]:
            if isinstance(error, dict):
                status = f" HTTP {error['status']}" if "status" in error else ""
                print(f"Retrieval error ({error['source']}) {error['error']}{status}", file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(_format_human(result))

    if result["status"] == "gray" and evidence.get("retrieval_status") != "complete":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
