"""Offline tests for Task 4: evidence quality explanations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.quality import explain_quality

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _iso(dt):
    return dt.isoformat()


def _evidence(**overrides):
    base = {
        "repository": "acme/app",
        "issue": {
            "number": 1,
            "title": "Bug",
            "body": "",
            "state": "open",
            "author": "maintainer1",
            "author_association": "OWNER",
            "created_at": _iso(NOW - timedelta(days=10)),
            "updated_at": _iso(NOW - timedelta(days=1)),
            "closed_at": None,
            "html_url": "https://github.com/acme/app/issues/1",
            "labels": [],
            "assignees": [],
            "comment_count": 0,
        },
        "comments": [],
        "timeline": [],
        "pull_requests": [],
        "verified_discussions": [],
        "reviews": [],
        "fetched_at": _iso(NOW),
        "retrieval_status": "complete",
        "pr_discovery_scope": [
            "timeline_cross_references",
            "issue_body",
            "comments",
            "verified_links",
        ],
        "errors": [],
    }
    base.update(overrides)
    return base


def test_failed_retrieval_is_insufficient():
    result = explain_quality(_evidence(retrieval_status="failed"), now=NOW)
    assert result["quality"] == "Insufficient"
    assert any("failed" in r.lower() for r in result["reasons"])


def test_missing_verified_links_is_low():
    result = explain_quality(
        _evidence(pr_discovery_scope=["timeline_cross_references", "issue_body", "comments"]),
        now=NOW,
    )
    assert result["quality"] == "Low"
    assert any("verified" in r.lower() for r in result["reasons"])


def test_stale_evidence_is_low():
    ev = _evidence()
    ev["issue"]["updated_at"] = _iso(NOW - timedelta(days=200))
    result = explain_quality(ev, now=NOW)
    assert result["quality"] in ("Low", "Insufficient")


def test_clean_evidence_is_high_or_moderate():
    result = explain_quality(_evidence(), now=NOW)
    assert result["quality"] in ("High", "Moderate")
    assert result["reasons"]


def test_no_percentages_in_output():
    result = explain_quality(_evidence(), now=NOW)
    assert "percent" not in str(result).lower()
    assert "%" not in str(result)
