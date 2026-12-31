"""Invariant tests for Task 6: incomplete retrieval must never produce Green."""

from __future__ import annotations

from engine.classifier import classify_if_complete


def test_partial_retrieval_never_green():
    ev = {
        "repository": "acme/app",
        "issue": None,
        "comments": [],
        "timeline": [],
        "pull_requests": [],
        "verified_discussions": [],
        "reviews": [],
        "fetched_at": "2026-01-01T00:00:00+00:00",
        "retrieval_status": "partial",
        "pr_discovery_scope": [],
        "errors": [{"source": "timeline", "error": "Timeout"}],
    }
    result = classify_if_complete(ev)
    assert result["status"] != "green"


def test_failed_retrieval_never_green():
    ev = {
        "repository": "acme/app",
        "issue": None,
        "comments": [],
        "timeline": [],
        "pull_requests": [],
        "verified_discussions": [],
        "reviews": [],
        "fetched_at": None,
        "retrieval_status": "failed",
        "pr_discovery_scope": [],
        "errors": [{"source": "issue", "status": 404}],
    }
    result = classify_if_complete(ev)
    assert result["status"] == "gray"


def test_missing_verified_links_coverage_is_not_green():
    ev = {
        "repository": "acme/app",
        "issue": {
            "number": 1, "title": "Bug", "body": "", "state": "open",
            "author": "alice", "created_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-10T00:00:00Z", "closed_at": None,
            "html_url": "https://github.com/acme/app/issues/1", "assignees": []
        },
        "comments": [],
        "timeline": [],
        "pull_requests": [],
        "verified_discussions": [],
        "reviews": [],
        "fetched_at": "2026-01-01T00:00:00+00:00",
        "retrieval_status": "partial",
        "pr_discovery_scope": [
            "timeline_cross_references", "issue_body", "comments"
        ],
        "errors": [{"source": "verified_links", "error": "MissingVerifiedLinkCoverage"}],
    }
    result = classify_if_complete(ev)
    assert result["status"] != "green"
