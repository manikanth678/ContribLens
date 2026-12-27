"""Investigate a public GitHub issue end-to-end."""

from __future__ import annotations

import argparse
import json
import sys

from engine.classifier import classify_if_complete

STATUS_EMOJI = {"green": "🟢", "yellow": "🟡", "red": "🔴", "gray": "⚪"}
STATUS_LABEL = {
    "green": "Available", "yellow": "Caution",
    "red": "Taken", "gray": "Unknown",
}


def parse_issue_url(url: str) -> tuple[str, int]:
    """Return (owner/repo, issue_number) or raise ValueError."""
    parts = url.strip().rstrip("/").split("/")
    if "github.com" not in parts:
        raise ValueError(f"not a GitHub URL: {url}")
    i = parts.index("github.com")
    if len(parts) < i + 4:
        raise ValueError(f"not an issue URL: {url}")
    owner, repo, kind, number = parts[i + 1], parts[i + 2], parts[i + 3], parts[i + 4]
    if kind != "issues":
        raise ValueError(f"not an issue URL (expected /issues/<n>): {url}")
    try:
        return f"{owner}/{repo}", int(number)
    except ValueError as exc:
        raise ValueError(f"issue number is not an integer: {number}") from exc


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
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Investigate a public GitHub issue and classify it."
    )
    parser.add_argument("url", help="Full GitHub issue URL")
    parser.add_argument("--json", action="store_true",
                        help="Print raw result JSON instead of a report.")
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
    except Exception as exc:
        print(f"error: retrieval failed: {exc}", file=sys.stderr)
        return 1

    result = classify_if_complete(evidence)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(_format_human(result))

    if result["status"] == "gray" and evidence.get("retrieval_status") != "complete":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
