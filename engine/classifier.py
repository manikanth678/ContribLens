"""Four-state classifier for ClaimTrace evidence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .rules import (
    Signal,
    analyze_comments,
    detect_assignment,
    detect_competing_prs,
    detect_issue_closed,
    detect_linked_prs,
    detect_staleness,
)
from .schema import SchemaError, validate_evidence

RED_KINDS = {
    "issue_closed",
    "assigned",
    "open_linked_pr",
    "merged_linked_pr",
    "maintainer_working",
}
YELLOW_KINDS = {
    "closed_unmerged_pr",
    "ownership_claim",
    "maintainer_hold",
}


def _empty_result(
    status: str,
    reasons: list[str],
    next_action: str,
    evidence_urls: list[str],
    signals: list[dict],
) -> dict[str, Any]:
    return {
        "status": status,
        "reasons": reasons,
        "next_action": next_action,
        "evidence_urls": evidence_urls,
        "signals": signals,
    }


def _collect_urls(signals: list[Signal]) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for s in signals:
        if s.url and s.url not in seen:
            urls.append(s.url)
            seen.add(s.url)
    return urls


def _next_action(status: str, active: list[Signal], retrieval_status: str) -> str:
    if retrieval_status == "partial":
        return "Re-run retrieval to confirm, then re-classify."
    if status == "green":
        return "Comment on the issue stating your intent, then open a PR."
    if status == "red":
        kinds = {s.kind for s in active}
        if "merged_linked_pr" in kinds:
            return "Already fixed by a merged PR; look for another open issue."
        if "open_linked_pr" in kinds:
            return "Someone is already working on it; avoid duplicating effort."
        if "assigned" in kinds:
            return "Issue is assigned; pick a different issue."
        if "issue_closed" in kinds:
            return "Issue is closed; look for an open issue instead."
        if "maintainer_working" in kinds:
            return "A maintainer is working on this; pick a different issue."
        return "Issue is taken; pick a different issue."
    if status == "yellow":
        kinds = {s.kind for s in active}
        if "maintainer_hold" in kinds:
            return "A maintainer asked to wait; check back after the discussion."
        if "ownership_claim" in kinds:
            return "Someone expressed intent but no PR yet; coordinate first."
        if "closed_unmerged_pr" in kinds:
            return "A prior PR was closed unmerged; ask if a rework is welcome."
        return "There is cautionary evidence; read the thread before starting."
    return "Evidence is stale or incomplete; re-run retrieval or ask a maintainer."


def classify_issue(
    evidence: dict,
    now: datetime | None = None,
    max_age_days: int = 90,
) -> dict[str, Any]:
    """Classify an issue into green / yellow / red / gray."""
    if now is None:
        now = datetime.now(timezone.utc)

    try:
        validate_evidence(evidence)
    except SchemaError as exc:
        return _empty_result(
            status="gray",
            reasons=[f"Evidence is invalid: {exc}"],
            next_action="Ask the retriever to fix the evidence JSON and re-run.",
            evidence_urls=[],
            signals=[],
        )

    retrieval_status = evidence["retrieval_status"]
    if retrieval_status == "failed":
        errs = evidence.get("errors") or []
        detail = f" ({'; '.join(map(str, errs))})" if errs else ""
        return _empty_result(
            status="gray",
            reasons=[f"Evidence retrieval failed{detail}"],
            next_action="Re-run retrieval or fetch the issue manually.",
            evidence_urls=[],
            signals=[],
        )

    issue = evidence["issue"]

    signals: list[Signal] = []

    for sig in (detect_issue_closed(issue), detect_assignment(issue)):
        if sig is not None:
            signals.append(sig)

    signals.extend(detect_linked_prs(evidence))
    signals.extend(detect_competing_prs(evidence))
    signals.extend(analyze_comments(evidence))

    stale = detect_staleness(evidence, now, max_age_days)
    if stale is not None:
        signals.append(stale)

    red = [s for s in signals if s.kind in RED_KINDS]
    yellow = [s for s in signals if s.kind in YELLOW_KINDS]
    stale_only = [s for s in signals if s.kind == "stale"]

    if red:
        status, active = "red", red
    elif yellow:
        status, active = "yellow", yellow
    elif stale_only:
        status, active = "gray", stale_only
    elif retrieval_status == "partial":
        status, active = "gray", []
    else:
        status, active = "green", []

    reasons = [s.text for s in active]
    if not reasons and status == "green":
        reasons = ["Issue is open with no assignees, linked PRs, or ownership claims."]
    if retrieval_status == "partial" and not any(
        "partial" in r.lower() for r in reasons
    ):
        reasons.append("Evidence retrieval was partial; result may be incomplete.")

    evidence_urls = _collect_urls(active)
    issue_url = issue.get("html_url")
    if issue_url and issue_url not in evidence_urls:
        evidence_urls.insert(0, issue_url)

    return {
        "status": status,
        "reasons": reasons,
        "next_action": _next_action(status, active, retrieval_status),
        "evidence_urls": evidence_urls,
        "signals": [s.to_dict() for s in signals],
    }


def classify_if_complete(
    evidence: dict,
    now=None,
    max_age_days: int = 90,
) -> dict:
    """Backend-facing entry point. Never raises.

    - complete  -> classify_issue() result unchanged
    - partial   -> gray result with a partial-retrieval reason
    - failed    -> gray result with the retrieval errors in reasons
    - malformed -> gray result with an "invalid" reason
    """
    try:
        result = classify_issue(evidence, now=now, max_age_days=max_age_days)
    except Exception as exc:
        return {
            "status": "gray",
            "reasons": [f"Evidence is invalid: {exc}"],
            "next_action": "Ask the retriever to fix the evidence JSON and re-run.",
            "evidence_urls": [],
            "signals": [],
        }

    status = evidence.get("retrieval_status") if isinstance(evidence, dict) else None
    if status == "complete":
        return result

    errors = evidence.get("errors") if isinstance(evidence, dict) else []
    reasons = list(result.get("reasons") or [])
    if status == "partial":
        if not any("partial" in r.lower() for r in reasons):
            reasons.append("Evidence retrieval was partial; result may be incomplete.")
    elif status == "failed":
        reasons = (
            [f"Evidence retrieval failed: {'; '.join(map(str, errors))}"]
            if errors
            else ["Evidence retrieval failed."]
        )
    return {
        "status": "gray",
        "reasons": reasons,
        "next_action": result.get(
            "next_action",
            "Re-run retrieval or fetch the issue manually.",
        ),
        "evidence_urls": result.get("evidence_urls", []),
        "signals": result.get("signals", []),
    }
