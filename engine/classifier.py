"""Four-state classifier for ClaimTrace evidence."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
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
from .schema import SchemaError, parse_iso, validate_evidence


# Signals that represent a confirmed, current blocker.
#
# NOTE: `open_linked_pr` is intentionally absent. Its status contribution
# depends on the attribution category in `signal.extra["attribution"]` and is
# decided in `_classify_signals`:
#   - verified_link (fresh)           -> Red
#   - verified_link (stale)           -> Yellow
#   - explicit_issue_reference        -> Yellow
#   - probable_scope_overlap          -> Yellow
#   - incidental_mention              -> informational (no status effect)
RED_KINDS = {
    "issue_closed",
    "assigned",
    "merged_linked_pr",
    "maintainer_working",
}

YELLOW_KINDS = {
    "closed_unmerged_pr",
    "ownership_claim",
    "conditional_interest",
    "maintainer_hold",
    "triage_hold",
    "possible_competing_pr",
}

# Configurable evidence-age policies. Overridable per classification call.
OWNERSHIP_CLAIM_MAX_AGE_DAYS = 30
COMPETING_PR_ACTIVITY_MAX_AGE_DAYS = 14

# Attribution categories that must not affect status at all.
_INFORMATIONAL_ATTRIBUTIONS = frozenset({"incidental_mention"})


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
        for url in [*s.extra.get("released_urls", []), s.url]:
            if url and url not in seen:
                urls.append(url)
                seen.add(url)
    return urls


def _latest_signal_time(signal: Signal) -> datetime | None:
    """Best available activity timestamp for staleness checks.

    PR signals carry activity timestamps in `extra`; other signals carry
    them in `created_at`.
    """
    for key in ("pr_updated_at", "pr_merged_at", "pr_closed_at", "pr_created_at"):
        value = signal.extra.get(key)
        if value:
            try:
                return parse_iso(value)
            except (TypeError, ValueError):
                continue
    return signal.created_at


def _is_stale_signal(
    signal: Signal, now: datetime, max_age_days: int
) -> bool:
    ts = _latest_signal_time(signal)
    if ts is None:
        return False
    return (now - ts) > timedelta(days=max_age_days)


def _classify_signals(
    signals: list[Signal],
    now: datetime,
    ownership_claim_max_age_days: int,
    competing_pr_activity_max_age_days: int,
) -> tuple[list[Signal], list[Signal], list[Signal]]:
    """Split signals into red / yellow / informational buckets.

    Attribution-aware for `open_linked_pr`. See ``RED_KINDS`` comment.
    """
    red: list[Signal] = []
    yellow: list[Signal] = []
    informational: list[Signal] = []
    for s in signals:
        if s.kind == "open_linked_pr":
            attribution = s.extra.get("attribution")
            if attribution == "verified_link":
                if _is_stale_signal(s, now, competing_pr_activity_max_age_days):
                    yellow.append(s)
                else:
                    red.append(s)
                continue
            if attribution == "explicit_issue_reference":
                # Textual closing reference ("Fixes #N"). Preserved as Red to
                # match pre-PR behavior: it is a claim of competing work,
                # not a weak mention.
                red.append(s)
                continue
            # probable_scope_overlap and incidental_mention -> Yellow
            yellow.append(s)
            continue
        if s.kind in RED_KINDS:
            red.append(s)
            continue
        if s.kind in YELLOW_KINDS:
            yellow.append(s)
            continue
        informational.append(s)
    return red, yellow, informational


def _next_action(
    status: str,
    active: list[Signal],
    retrieval_status: str,
    now: datetime,
    competing_pr_activity_max_age_days: int,
) -> str:
    if retrieval_status == "partial":
        return "Re-run retrieval to confirm, then re-classify."
    if status == "green":
        return "Check the latest discussion and coordinate with maintainers before opening a PR."
    if status == "red":
        kinds = {s.kind for s in active}
        if "merged_linked_pr" in kinds:
            return "Check what the merged PR covered and ask whether further work is needed."
        if "open_linked_pr" in kinds:
            return "Check the open PR and coordinate with those working on it before duplicating effort."
        if "assigned" in kinds:
            return "Issue is assigned; pick a different issue."
        if "issue_closed" in kinds:
            return "Issue is closed; look for an open issue instead."
        if "maintainer_working" in kinds:
            return "A maintainer is working on this; pick a different issue."
        return "Review the blocking evidence before starting."
    if status == "yellow":
        kinds = {s.kind for s in active}
        # Stale verified-link PR: ask the author before assuming abandoned.
        for s in active:
            if (
                s.kind == "open_linked_pr"
                and s.extra.get("attribution") == "verified_link"
                and _is_stale_signal(s, now, competing_pr_activity_max_age_days)
            ):
                return (
                    "A previously verified PR appears inactive; ask the "
                    "author whether they still plan to finish it."
                )
        if kinds & {"maintainer_hold", "triage_hold"}:
            return "Wait for triage or clarification; check the discussion with a maintainer."
        if kinds & {"possible_competing_pr", "open_linked_pr"}:
            return "Check whether the referenced PR addresses this issue and coordinate first."
        if "ownership_claim" in kinds:
            return "A contribution was offered. Confirm the contributor's plans before starting."
        if "closed_unmerged_pr" in kinds:
            return "A prior PR was closed unmerged; ask if a rework is welcome."
        return "There is cautionary evidence; read the thread before starting."
    return "Evidence is stale or incomplete; re-run retrieval or ask a maintainer."


def classify_issue(
    evidence: dict,
    now: datetime | None = None,
    max_age_days: int = 90,
    *,
    ownership_claim_max_age_days: int = OWNERSHIP_CLAIM_MAX_AGE_DAYS,
    competing_pr_activity_max_age_days: int = COMPETING_PR_ACTIVITY_MAX_AGE_DAYS,
) -> dict[str, Any]:
    """Classify an issue into green / yellow / red / gray.

    The four-state status is kept separate from evidence quality; see
    `engine/quality.py` for the quality explanation module.
    """
    if now is None:
        now = datetime.now(timezone.utc)

    try:
        validate_evidence(evidence, now=now)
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
        return _failed(evidence["errors"])

    issue = evidence["issue"]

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

    red, yellow, _informational = _classify_signals(
        signals,
        now,
        ownership_claim_max_age_days,
        competing_pr_activity_max_age_days,
    )
    stale_only = [s for s in signals if s.kind == "stale"]
    released = [
        s for s in signals if s.kind in ("claim_withdrawn", "hold_released")
    ]

    if (
        "fetched_at" in evidence
        and now - parse_iso(evidence["fetched_at"]) > timedelta(days=max_age_days)
    ):
        status, active = "gray", [
            Signal(
                "stale_capture",
                "issue",
                text="The saved evidence is stale.",
                url=issue["html_url"],
            )
        ]
        signals.extend(active)
    elif red:
        status, active = "red", red
    elif yellow:
        status, active = "yellow", yellow
    elif stale_only:
        status, active = "gray", stale_only
    elif retrieval_status == "partial":
        status, active = "gray", []
    else:
        status, active = "green", []

    reasons = list(dict.fromkeys(s.text for s in active))
    if not reasons and status == "green":
        reasons = list(dict.fromkeys(s.text for s in released))
        reasons.append(
            "No current assignment or competing contribution was observed "
            "in the checked evidence."
        )
    if retrieval_status == "partial" and not any(
        "partial" in r.lower() for r in reasons
    ):
        reasons.append("Evidence retrieval was partial; result may be incomplete.")

    # Annotate stale-but-still-blocking signals so callers see why
    # clarification is required rather than a silent Green.
    if status in ("yellow", "red"):
        for s in active:
            if (
                s.kind == "ownership_claim"
                and _is_stale_signal(
                    s, now, ownership_claim_max_age_days
                )
            ):
                note = (
                    "An ownership claim is older than the configured age "
                    "policy; confirm whether the contributor is still "
                    "working on it."
                )
                if note not in reasons:
                    reasons.append(note)
            if (
                s.kind == "open_linked_pr"
                and s.extra.get("attribution") == "verified_link"
                and _is_stale_signal(
                    s, now, competing_pr_activity_max_age_days
                )
            ):
                note = (
                    "A verified open PR has not been updated within the "
                    "configured activity window; confirm whether it is "
                    "still active."
                )
                if note not in reasons:
                    reasons.append(note)

    evidence_urls = _collect_urls(active + released)
    issue_url = issue.get("html_url")
    if issue_url and issue_url not in evidence_urls:
        evidence_urls.insert(0, issue_url)
    evidence_urls.extend(evidence.get("verified_discussions", []))

    return {
        "status": status,
        "reasons": reasons,
        "next_action": _next_action(
            status,
            active,
            retrieval_status,
            now,
            competing_pr_activity_max_age_days,
        ),
        "evidence_urls": evidence_urls,
        "signals": [s.to_dict() for s in signals],
    }


def _failed(errors: Any) -> dict:
    """Do not echo untrusted exception text, response bodies or credentials."""
    codes = set()
    if isinstance(errors, list):
        for error in errors:
            if isinstance(error, dict):
                code = error.get("status")
                if type(code) is int and 400 <= code <= 599:
                    codes.add(str(code))
            elif isinstance(error, str):
                codes.update(re.findall(r"\bHTTP\s+([45]\d\d)\b", error, re.I))
    detail = f" (HTTP {', '.join(sorted(codes))})" if codes else ""
    return _empty_result(
        "gray",
        [f"Evidence retrieval failed{detail}."],
        "Re-run retrieval or fetch the issue manually.",
        [],
        [],
    )


def classify_if_complete(
    evidence: dict,
    now=None,
    max_age_days: int = 90,
    *,
    raise_on_error: bool = False,
    ownership_claim_max_age_days: int = OWNERSHIP_CLAIM_MAX_AGE_DAYS,
    competing_pr_activity_max_age_days: int = COMPETING_PR_ACTIVITY_MAX_AGE_DAYS,
) -> dict:
    """Backend-facing entry point. Abstain on errors by default.

    - complete  -> classify_issue() result unchanged
    - partial   -> gray result with a partial-retrieval reason
    - failed    -> gray result with safe HTTP status details
    - malformed -> gray result with an "invalid" reason

    The evaluator opts into propagating unexpected exceptions so it can
    distinguish a classifier crash from an actual Gray prediction.
    """
    status = evidence.get("retrieval_status") if isinstance(evidence, dict) else None
    if status == "failed":
        return _failed(evidence.get("errors"))
    try:
        result = classify_issue(
            evidence,
            now=now,
            max_age_days=max_age_days,
            ownership_claim_max_age_days=ownership_claim_max_age_days,
            competing_pr_activity_max_age_days=competing_pr_activity_max_age_days,
        )
    except Exception:
        if raise_on_error:
            raise
        return {
            "status": "gray",
            "reasons": ["Evidence is invalid or could not be classified."],
            "next_action": "Ask the retriever to fix the evidence JSON and re-run.",
            "evidence_urls": [],
            "signals": [],
        }

    if status == "complete":
        return result

    reasons = list(result.get("reasons") or [])
    if status == "partial":
        if not any("partial" in r.lower() for r in reasons):
            reasons.append("Evidence retrieval was partial; result may be incomplete.")
    return {
        "status": "gray",
        "reasons": reasons,
        "next_action": "Re-run retrieval with complete evidence before deciding.",
        "evidence_urls": result.get("evidence_urls", []),
        "signals": result.get("signals", []),
    }
