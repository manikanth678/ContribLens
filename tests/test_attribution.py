"""Offline tests for Task 2: PR attribution categories."""

from __future__ import annotations

from engine.rules import _attribution, _classify_pr_signal


def _pr(**overrides):
    base = {
        "number": 42,
        "title": "fix: something",
        "body": "",
        "state": "open",
        "merged": False,
        "repository": "acme/app",
        "url": "https://github.com/acme/app/pull/42",
        "html_url": "https://github.com/acme/app/pull/42",
        "author": "alice",
    }
    base.update(overrides)
    return base


def test_verified_link_via_linked_issue():
    assert _attribution(_pr(linked_issue=7), 7, "acme/app") == "verified_link"


def test_verified_link_via_relationship_field():
    assert _attribution(_pr(relationship="verified_link"), 7, "acme/app") == "verified_link"


def test_explicit_issue_reference_from_text():
    pr = _pr(body="This fixes #7 by adding validation.")
    assert _attribution(pr, 7, "acme/app") == "explicit_issue_reference"


def test_incidental_mention_from_text():
    pr = _pr(body="Related to #7, though this PR only updates docs.")
    assert _attribution(pr, 7, "acme/app") == "incidental_mention"


def test_cross_repo_number_is_ignored():
    pr = _pr(body="See other/repo#7 for context.")
    assert _attribution(pr, 7, "acme/app") is None


def test_probable_overlap_from_collector_relationship():
    pr = _pr(relationship="cross_reference")
    assert _attribution(pr, 7, "acme/app") == "probable_scope_overlap"


def test_incidental_mention_signal_is_not_verified():
    pr = _pr(body="Related to #7, though this PR only updates docs.")
    sig = _classify_pr_signal(pr, "incidental_mention")
    assert sig.extra["attribution"] == "incidental_mention"
    assert sig.kind == "open_linked_pr"


def test_closed_unmerged_pr_kind():
    pr = _pr(state="closed", merged=False)
    sig = _classify_pr_signal(pr, "verified_link")
    assert sig.kind == "closed_unmerged_pr"


def test_merged_verified_pr_kind():
    pr = _pr(state="closed", merged=True, merged_at="2025-12-01T00:00:00+00:00")
    sig = _classify_pr_signal(pr, "verified_link")
    assert sig.kind == "merged_linked_pr"


def test_merged_unverified_pr_is_possible_competing():
    pr = _pr(state="closed", merged=True, merged_at="2025-12-01T00:00:00+00:00")
    sig = _classify_pr_signal(pr, "explicit_issue_reference")
    assert sig.kind == "possible_competing_pr"
