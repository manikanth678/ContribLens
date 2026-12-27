"""Detector unit tests."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.rules import (
    ACTIVE_CLAIM_PATTERNS,
    INTENT_CLAIM_PATTERNS,
    MAINTAINER_HOLD_PATTERNS,
    Signal,
    analyze_comments,
    detect_assignment,
    detect_competing_prs,
    detect_issue_closed,
    detect_linked_prs,
    detect_staleness,
    latest_evidence_time,
)

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _base_issue(**overrides):
    issue = {
        "number": 101,
        "title": "t",
        "body": "b",
        "state": "open",
        "author": "alice",
        "created_at": "2026-12-10T09:00:00Z",
        "updated_at": "2026-12-10T09:00:00Z",
        "closed_at": None,
        "html_url": "https://github.com/acme/widget/issues/101",
        "assignees": [],
    }
    issue.update(overrides)
    return issue


def _evidence(issue=None, comments=None, prs=None):
    return {
        "issue": issue or _base_issue(),
        "comments": comments or [],
        "pull_requests": prs or [],
        "retrieval_status": "complete",
        "errors": [],
    }


def _comment(body, assoc="NONE", author="u"):
    return {
        "author": author,
        "author_association": assoc,
        "body": body,
        "created_at": "2026-12-12T09:00:00Z",
        "html_url": "https://x/1",
    }


def _pr(**overrides):
    pr = {
        "number": 200, "title": "p", "body": "", "state": "open",
        "merged": False, "merged_at": None, "author": "u",
        "linked_issue": 101, "html_url": "https://github.com/acme/widget/pull/200",
    }
    pr.update(overrides)
    return pr


# ---------------------------------------------------------------------------
# Pattern bank coverage (parametrized to keep the test count honest)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    "I'd like to work on this",
    "I would like to work on this.",
    "Can I work on this?",
    "May I work on this?",
    "I want to work on this",
    "I'm interested in working on this",
    "I'm happy to take this",
    "I'd like to take this one",
    "I would like to pick up this",
])
def test_intent_patterns_match(body):
    assert any(p.search(body) for p in INTENT_CLAIM_PATTERNS), body


@pytest.mark.parametrize("body", [
    "I'll take this",
    "I will work on this",
    "I can take this",
    "I'm working on this",
    "I am working on this",
    "I'm on it",
    "I've got this",
    "I have taken this",
    "I'll submit a PR",
    "I can open a PR",
    "Please assign me",
    "Assign me",
    "I'm handling this",
])
def test_active_patterns_match(body):
    assert any(p.search(body) for p in ACTIVE_CLAIM_PATTERNS), body


@pytest.mark.parametrize("body", [
    "Let's wait for design",
    "Hold off on this",
    "Needs more info",
    "Needs information",
    "We're discussing this",
    "We are still discussing",
    "Not ready yet",
    "Pending decision",
    "Please hold",
    "Please wait",
    "Don't work on this",
    "Do not start this",
    "This is reserved",
])
def test_hold_patterns_match(body):
    assert any(p.search(body) for p in MAINTAINER_HOLD_PATTERNS), body


# ---------------------------------------------------------------------------
# Comment analysis
# ---------------------------------------------------------------------------

def test_non_maintainer_hold_is_ignored():
    """Edge case from the spec: a non-maintainer saying 'don't work on this'
    must NOT trigger a signal."""
    ev = _evidence(comments=[_comment("Don't work on this", assoc="NONE")])
    kinds = {s.kind for s in analyze_comments(ev)}
    assert "maintainer_hold" not in kinds


def test_maintainer_hold_triggers():
    ev = _evidence(comments=[_comment("Let's wait for design", assoc="MEMBER")])
    kinds = {s.kind for s in analyze_comments(ev)}
    assert "maintainer_hold" in kinds


def test_maintainer_working_triggers_red():
    ev = _evidence(comments=[_comment("I'm working on this", assoc="OWNER")])
    kinds = {s.kind for s in analyze_comments(ev)}
    assert "maintainer_working" in kinds


def test_non_maintainer_working_becomes_ownership_claim():
    ev = _evidence(comments=[_comment("I'm working on this", assoc="NONE")])
    kinds = {s.kind for s in analyze_comments(ev)}
    assert "ownership_claim" in kinds
    assert "maintainer_working" not in kinds


def test_maintainer_intent_is_ownership_claim_not_working():
    ev = _evidence(comments=[_comment("I'd like to work on this", assoc="MEMBER")])
    kinds = {s.kind for s in analyze_comments(ev)}
    assert "ownership_claim" in kinds
    assert "maintainer_working" not in kinds


def test_multiple_ownership_claims():
    ev = _evidence(comments=[
        _comment("I'd like to work on this", author="u1"),
        _comment("I'll take this", author="u2"),
    ])
    claims = [s for s in analyze_comments(ev) if s.kind == "ownership_claim"]
    assert len(claims) == 2


def test_empty_body_handled():
    ev = _evidence(comments=[_comment("")])
    assert analyze_comments(ev) == []


# ---------------------------------------------------------------------------
# PR detection
# ---------------------------------------------------------------------------

def test_open_linked_pr():
    ev = _evidence(prs=[_pr(state="open", merged=False)])
    sigs = detect_linked_prs(ev)
    assert [s.kind for s in sigs] == ["open_linked_pr"]


def test_merged_linked_pr():
    ev = _evidence(prs=[_pr(state="closed", merged=True,
                            merged_at="2026-12-15T00:00:00Z")])
    sigs = detect_linked_prs(ev)
    assert [s.kind for s in sigs] == ["merged_linked_pr"]


def test_closed_unmerged_pr():
    ev = _evidence(prs=[_pr(state="closed", merged=False)])
    sigs = detect_linked_prs(ev)
    assert [s.kind for s in sigs] == ["closed_unmerged_pr"]


def test_pr_text_reference_full_slug():
    ev = _evidence(prs=[_pr(linked_issue=None, body="See acme/widget#101")])
    sigs = detect_linked_prs(ev)
    assert any(s.kind == "open_linked_pr" for s in sigs)


def test_pr_text_reference_bare_hash():
    ev = _evidence(prs=[_pr(linked_issue=None, body="Fixes #101")])
    sigs = detect_linked_prs(ev)
    assert any(s.kind == "open_linked_pr" for s in sigs)


def test_pr_text_reference_different_issue():
    ev = _evidence(prs=[_pr(linked_issue=None, body="Fixes #999")])
    sigs = detect_linked_prs(ev)
    assert sigs == []


def test_competing_prs():
    ev = _evidence(prs=[
        _pr(number=200, state="open"),
        _pr(number=201, state="open"),
    ])
    sigs = detect_competing_prs(ev)
    assert [s.kind for s in sigs] == ["competing_prs"]


def test_no_competing_prs_with_one():
    ev = _evidence(prs=[_pr(state="open")])
    assert detect_competing_prs(ev) == []


# ---------------------------------------------------------------------------
# Issue detectors
# ---------------------------------------------------------------------------

def test_issue_closed_detected():
    issue = _base_issue(state="closed")
    assert detect_issue_closed(issue).kind == "issue_closed"


def test_issue_open_not_closed():
    assert detect_issue_closed(_base_issue()) is None


def test_assignment_detected():
    issue = _base_issue(assignees=["bob"])
    sig = detect_assignment(issue)
    assert sig.kind == "assigned"
    assert "bob" in sig.text


def test_no_assignment():
    assert detect_assignment(_base_issue()) is None


# ---------------------------------------------------------------------------
# Staleness
# ---------------------------------------------------------------------------

def test_latest_evidence_uses_comments():
    ev = _evidence(comments=[{
        "author": "u", "author_association": "NONE", "body": "x",
        "created_at": "2026-12-19T00:00:00Z", "html_url": "https://x",
    }])
    assert latest_evidence_time(ev) == datetime(2026, 12, 19, tzinfo=timezone.utc)


def test_staleness_fresh():
    ev = _evidence()
    assert detect_staleness(ev, NOW, 90) is None


def test_staleness_old():
    ev = _evidence(issue=_base_issue(updated_at="2026-08-01T00:00:00Z"))
    sig = detect_staleness(ev, NOW, 90)
    assert sig is not None and sig.kind == "stale"


def test_staleness_exactly_at_threshold_not_stale():
    # updated_at is exactly 90 days before NOW (2026-12-20 - 90d = 2026-09-21)
    ev = _evidence(issue=_base_issue(updated_at="2026-09-21T00:00:00Z"))
    assert detect_staleness(ev, NOW, 90) is None
