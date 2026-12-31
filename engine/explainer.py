"""Human-readable report rendering for ClaimTrace results."""

from __future__ import annotations

STATUS_EMOJI = {
    "green": "🟢",
    "yellow": "🟡",
    "red": "🔴",
    "gray": "⚪",
}

STATUS_LABEL = {
    "green": "No competing work observed",
    "yellow": "Caution",
    "red": "Assigned, closed or competing work",
    "gray": "Unknown",
}


def explain(result: dict) -> str:
    """Render a classification result as a readable report."""
    lines: list[str] = []
    emoji = STATUS_EMOJI.get(result["status"], "?")
    label = STATUS_LABEL.get(result["status"], result["status"])
    lines.append(f"{emoji} {label.upper()} ({result['status']})")
    lines.append("")
    if result["reasons"]:
        lines.append("Reasons:")
        for r in result["reasons"]:
            lines.append(f"  - {r}")
    lines.append("")
    lines.append(f"Next action: {result['next_action']}")
    if result["evidence_urls"]:
        lines.append("")
        lines.append("Evidence URLs:")
        for u in result["evidence_urls"]:
            lines.append(f"  - {u}")
    return "\n".join("".join(c if c.isprintable() else " " for c in line) for line in lines)
