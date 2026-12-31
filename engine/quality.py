"""Deterministic evidence-quality explanation for ClaimTrace.

Quality describes how confident we are in the evidence, not what the
evidence says. It is kept separate from the four-state classification.
No percentages or heuristic confidence scores are produced.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .rules import Signal, latest_evidence_time

QUALITY_LEVELS = ("High", "Moderate", "Low", "Insufficient")
_QUALITY_RANK = {level: i for i, level in enumerate(QUALITY_LEVELS)}

_EXPECTED_DISCOVERY = frozenset({
    "timeline_cross_references",
    "issue_body",
    "comments",
    "verified_links",
})


def explain_quality(
    evidence: dict,
    signals: list[Signal] | None = None,
    now: datetime | None = None,
    max_age_days: int = 90,
) -> dict[str, Any]:
    """Return a deterministic quality explanation.

    Quality is one of ``High``, ``Moderate``, ``Low``, ``Insufficient``.
    Every downgrade is justified by at least one reason, and evidence URLs
    are listed wherever they exist. No percentages are produced.
    """
    if now is None:
        now = datetime.now(timezone.utc)

    if signals is None:
        signals = _build_signals(evidence, now, max_age_days)

    level = "High"

    def downgrade(to: str) -> None:
        nonlocal level
        if _QUALITY_RANK[to] > _QUALITY_RANK[level]:
            level = to

    reasons: list[str] = []
    supporting: list[str] = []
    seen_urls: set[str] = set()

    def support(url: str | None) -> None:
        if url and url not in seen_urls:
            supporting.append(url)
            seen_urls.add(url)

    retrieval = evidence.get("retrieval_status", "complete")
    if retrieval == "failed":
        downgrade("Insufficient")
        reasons.append("Evidence retrieval failed.")
    elif retrieval == "partial":
        downgrade("Low")
        reasons.append("Evidence retrieval was partial; some sources were unavailable.")

    scope = evidence.get("pr_discovery_scope")
    if scope is None:
        downgrade("Moderate")
        reasons.append("Discovery source coverage was not recorded in the evidence.")
    else:
        missing = _EXPECTED_DISCOVERY - set(scope)
        if missing:
            downgrade("Moderate")
            reasons.append(f"Discovery source(s) missing: {', '.join(sorted(missing))}.")
        if "verified_links" in missing:
            downgrade("Low")
            reasons.append(
                "GitHub's verified link connection was not consulted, so a "
                "closing PR link could be missing."
            )

    try:
        latest = latest_evidence_time(evidence)
        age_days = max(0, (now - latest).days)
        if age_days > max_age_days:
            downgrade("Low")
            reasons.append(
                f"Most recent evidence is {age_days} days old "
                f"(threshold {max_age_days})."
            )
    except (KeyError, ValueError, TypeError):
        downgrade("Insufficient")
        reasons.append("Could not determine the age of the evidence.")

    pr_signals = [
        s for s in signals
        if s.kind in ("open_linked_pr", "possible_competing_pr", "merged_linked_pr")
    ]
    verified = [s for s in pr_signals if s.extra.get("attribution") == "verified_link"]
    if verified:
        reasons.append("At least one PR is linked by GitHub's verified closing reference.")
        for s in verified:
            support(s.url)
    elif pr_signals:
        downgrade("Moderate")
        reasons.append("PR references exist, but none are GitHub-verified closing links.")
        for s in pr_signals:
            support(s.url)

    claims = [s for s in signals if s.kind == "ownership_claim"]
    claim_authors = {s.author for s in claims if s.author}
    if len(claim_authors) > 1:
        downgrade("Moderate")
        reasons.append(f"{len(claim_authors)} different contributors reported ownership.")
        for s in claims:
            support(s.url)

    errors = evidence.get("errors") or []
    non_trivial = [
        e for e in errors
        if isinstance(e, dict) and e.get("error") not in ("MissingVerifiedLinkCoverage",)
    ]
    if non_trivial:
        downgrade("Moderate")
        reasons.append(f"{len(non_trivial)} retrieval error(s) reported.")

    if not reasons:
        reasons.append("All expected discovery sources were checked.")
        reasons.append("Evidence is recent and attribution is consistent.")
        support((evidence.get("issue") or {}).get("html_url"))

    return {
        "quality": level,
        "reasons": reasons,
        "supporting_evidence": supporting,
    }


def _build_signals(evidence: dict, now: datetime, max_age_days: int) -> list[Signal]:
    from .rules import (
        analyze_comments,
        detect_assignment,
        detect_competing_prs,
        detect_issue_closed,
        detect_linked_prs,
        detect_staleness,
    )

    issue = evidence.get("issue") or {}
    signals: list[Signal] = []
    for sig in (detect_issue_closed(issue), detect_assignment(issue)):
        if sig is not None:
            signals.append(sig)
    pr_signals = detect_linked_prs(evidence)
    signals.extend(pr_signals)
    signals.extend(detect_competing_prs(evidence, pr_signals))
    signals.extend(analyze_comments(evidence))
    stale = detect_staleness(evidence, now, max_age_days)
    if stale is not None:
        signals.append(stale)
    return signals
