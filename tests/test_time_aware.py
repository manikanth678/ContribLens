"""Offline tests for Task 3: time-aware evidence handling."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.classifier import (
    COMPETING_PR_ACTIVITY_MAX_AGE_DAYS,
    OWNERSHIP_CLAIM_MAX_AGE_DAYS,
    _classify_signals,
    _is_stale_signal,
    classify_issue,
)
from engine.rules import Signal

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _pr_signal(**extra) -> Signal:
    return Signal(kind="open_linked_pr", source="pr", extra=extra)


# ---------------------------------------------------------------------------
# Staleness helper
# ---------------------------------------------------------------------------

def test_old_ownership_claim_is_stale():
    sig = Signal(
        kind="ownership_claim",
        source="comment",
        author="alice",
        created_at=NOW - timedelta(days=45),
    )
    assert _is_stale_signal(sig, NOW, OWNERSHIP_CLAIM_MAX_AGE_DAYS) is True


def test_recent_ownership_claim_is_fresh():
    sig = Signal(
        kind="ownership_claim",
        source="comment",
        author="alice",
        created_at=NOW - timedelta(days=5),
    )
    assert _is_stale_signal(sig, NOW, OWNERSHIP_CLAIM_MAX_AGE_DAYS) is False


def test_pr_uses_updated_at_not_created_at():
    old_but_active = _pr_signal(
        attribution="verified_link",
        pr_created_at=_iso(NOW - timedelta(days=40)),
        pr_updated_at=_iso(NOW - timedelta(days=2)),
    )
    assert _is_stale_signal(old_but_active, NOW, COMPETING_PR_ACTIVITY_MAX_AGE_DAYS) is False

    stale = _pr_signal(
        attribution="verified_link",
        pr_created_at=_iso(NOW - timedelta(days=20)),
        pr_updated_at=_iso(NOW - timedelta(days=30)),
    )
    assert _is_stale_signal(stale, NOW, COMPETING_PR_ACTIVITY_MAX_AGE_DAYS) is True


# ---------------------------------------------------------------------------
# Signal classification
# ---------------------------------------------------------------------------

def test_fresh_verified_open_pr_is_red():
    pr = _pr_signal(
        attribution="verified_link",
        pr_updated_at=_iso(NOW - timedelta(days=1)),
    )
    red, yellow, _ = _classify_signals([pr], NOW, 30, 14)
    assert pr in red
    assert pr not in yellow


def test_stale_verified_open_pr_is_yellow_not_red():
    pr = _pr_signal(
        attribution="verified_link",
        pr_created_at=_iso(NOW - timedelta(days=60)),
        pr_updated_at=_iso(NOW - timedelta(days=30)),
    )
    red, yellow, _ = _classify_signals([pr], NOW, 30, 14)
    assert pr not in red
    assert pr in yellow


def test_recent_ownership_claim_stays_yellow():
    sig = Signal(
        kind="ownership_claim",
        source="comment",
        author="alice",
        created_at=NOW - timedelta(days=3),
    )
    red, yellow, _ = _classify_signals([sig], NOW, 30, 14)
    assert sig in yellow


def test_old_ownership_claim_stays_yellow_not_dropped():
    sig = Signal(
        kind="ownership_claim",
        source="comment",
        author="alice",
        created_at=NOW - timedelta(days=60),
    )
    red, yellow, _ = _classify_signals([sig], NOW, 30, 14)
    assert sig in yellow, "Old claim must not be silently discarded"


def test_configurable_ownership_age_policy():
    """With threshold 90, a 45-day-old claim is fresh (no stale annotation)."""
    sig = Signal(
        kind="ownership_claim",
        source="comment",
        author="alice",
        created_at=NOW - timedelta(days=45),
    )
    # Default 30: stale
    assert _is_stale_signal(sig, NOW, 30) is True
    # Configured 90: fresh
    assert _is_stale_signal(sig, NOW, 90) is False


# ---------------------------------------------------------------------------
# Full classify_issue integration
# ---------------------------------------------------------------------------

def _evidence(*, comments=(), pull_requests=(), issue_updated=None, now=NOW):
    if issue_updated is None:
        issue_updated = now - timedelta(days=1)
    return {
        "repository": "acme/app",
        "issue": {
            "number": 1,
            "title": "Bug",
            "body": "",
            "state": "open",
            "author": "maintainer1",
            "author_association": "OWNER",
            "created_at": _iso(issue_updated - timedelta(days=100)),
            "updated_at": _iso(issue_updated),
            "closed_at": None,
            "html_url": "https://github.com/acme/app/issues/1",
            "labels": [],
            "assignees": [],
            "comment_count": len(comments),
        },
        "comments": list(comments),
        "timeline": [],
        "pull_requests": list(pull_requests),
        "verified_discussions": [],
        "reviews": [],
        "fetched_at": _iso(now),
        "retrieval_status": "complete",
        "pr_discovery_scope": [
            "timeline_cross_references",
            "issue_body",
            "comments",
            "verified_links",
        ],
        "errors": [],
    }


def _old_claim(days: int) -> dict:
    ts = _iso(NOW - timedelta(days=days))
    return {
        "id": 1,
        "author": "alice",
        "author_association": "CONTRIBUTOR",
        "body": "I will take this issue.",
        "html_url": "https://github.com/acme/app/issues/1#issuecomment-1",
        "created_at": ts,
        "updated_at": ts,
    }


def test_old_claim_produces_yellow_with_clarification_reason():
    ev = _evidence(
        comments=[_old_claim(60)],
        issue_updated=NOW - timedelta(days=45),
    )
    result = classify_issue(ev, now=NOW)
    assert result["status"] == "yellow", result
    assert any(
        "age policy" in r.lower() for r in result["reasons"]
    ), result["reasons"]


def test_recent_claim_yellow_without_age_reason():
    ev = _evidence(
        comments=[_old_claim(5)],
        issue_updated=NOW - timedelta(days=1),
    )
    result = classify_issue(ev, now=NOW)
    assert result["status"] == "yellow", result
    assert not any("age policy" in r.lower() for r in result["reasons"])


def test_custom_age_policy_suppresses_stale_reason():
    """Setting the policy to 90 days makes a 45-day-old claim non-stale."""
    ev = _evidence(
        comments=[_old_claim(45)],
        issue_updated=NOW - timedelta(days=1),
    )
    result = classify_issue(
        ev,
        now=NOW,
        ownership_claim_max_age_days=90,
    )
    assert result["status"] == "yellow"
    assert not any("age policy" in r.lower() for r in result["reasons"])


# ---------------------------------------------------------------------------
# Evidence JSON contract
# ---------------------------------------------------------------------------

def test_signal_dict_keeps_existing_keys():
    sig = _pr_signal(
        attribution="verified_link",
        pr_created_at=_iso(NOW - timedelta(days=5)),
        pr_updated_at=_iso(NOW - timedelta(days=1)),
    )
    d = sig.to_dict()
    for key in ("kind", "source", "author", "text", "url", "created_at"):
        assert key in d, f"missing key: {key}"


def test_evidence_dict_is_not_mutated_by_classify():
    ev = _evidence(comments=[_old_claim(5)])
    before = set(ev.keys())
    classify_issue(ev, now=NOW)
    after = set(ev.keys())
    assert before == after
