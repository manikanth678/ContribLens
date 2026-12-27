"""Schema validation tests."""

from __future__ import annotations

import pytest

from engine.schema import (
    SchemaError,
    is_maintainer,
    parse_iso,
    validate_evidence,
)


def _valid():
    return {
        "issue": {
            "number": 1,
            "title": "t",
            "body": "b",
            "state": "open",
            "author": "u",
            "created_at": "2026-12-10T09:00:00Z",
            "updated_at": "2026-12-10T09:00:00Z",
            "closed_at": None,
            "html_url": "https://github.com/o/r/issues/1",
            "assignees": [],
        },
        "comments": [],
        "pull_requests": [],
        "retrieval_status": "complete",
        "errors": [],
    }


def test_valid_minimal_evidence_passes():
    validate_evidence(_valid())


@pytest.mark.parametrize("key", ["issue", "comments", "pull_requests",
                                 "retrieval_status", "errors"])
def test_missing_top_level_key(key):
    e = _valid()
    e.pop(key)
    with pytest.raises(SchemaError, match=f"missing key {key!r}"):
        validate_evidence(e)


@pytest.mark.parametrize("key", ["number", "title", "body", "state",
                                 "author", "created_at", "updated_at",
                                 "html_url", "assignees"])
def test_missing_issue_key(key):
    e = _valid()
    e["issue"].pop(key)
    with pytest.raises(SchemaError, match=f"missing key {key!r}"):
        validate_evidence(e)


@pytest.mark.parametrize("key", ["author", "author_association", "body",
                                 "created_at", "html_url"])
def test_missing_comment_key(key):
    e = _valid()
    e["comments"].append({
        "author": "u", "author_association": "NONE", "body": "hi",
        "created_at": "2026-12-10T09:00:00Z",
        "html_url": "https://x",
    })
    e["comments"][0].pop(key)
    with pytest.raises(SchemaError, match=f"missing key {key!r}"):
        validate_evidence(e)


@pytest.mark.parametrize("key", ["number", "title", "body", "state",
                                 "merged", "merged_at", "author",
                                 "linked_issue", "html_url"])
def test_missing_pr_key(key):
    e = _valid()
    e["pull_requests"].append({
        "number": 2, "title": "p", "body": "", "state": "open",
        "merged": False, "merged_at": None, "author": "u",
        "linked_issue": 1, "html_url": "https://x",
    })
    e["pull_requests"][0].pop(key)
    with pytest.raises(SchemaError, match=f"missing key {key!r}"):
        validate_evidence(e)


def test_invalid_issue_state():
    e = _valid()
    e["issue"]["state"] = "weird"
    with pytest.raises(SchemaError, match="issue.state"):
        validate_evidence(e)


def test_invalid_pr_state():
    e = _valid()
    e["pull_requests"].append({
        "number": 2, "title": "p", "body": "", "state": "weird",
        "merged": False, "merged_at": None, "author": "u",
        "linked_issue": 1, "html_url": "https://x",
    })
    with pytest.raises(SchemaError, match="pull_requests\\[0\\].state"):
        validate_evidence(e)


@pytest.mark.parametrize("bad", ["not-a-date", "2026-13-01T00:00:00Z", ""])
def test_invalid_timestamp(bad):
    with pytest.raises(SchemaError):
        parse_iso(bad)


def test_invalid_retrieval_status():
    e = _valid()
    e["retrieval_status"] = "weird"
    with pytest.raises(SchemaError, match="retrieval_status"):
        validate_evidence(e)


def test_errors_must_be_list():
    e = _valid()
    e["errors"] = "oops"
    with pytest.raises(SchemaError, match="'errors' must be a list"):
        validate_evidence(e)


def test_linked_issue_must_be_int_or_null():
    e = _valid()
    e["pull_requests"].append({
        "number": 2, "title": "p", "body": "", "state": "open",
        "merged": False, "merged_at": None, "author": "u",
        "linked_issue": "1", "html_url": "https://x",
    })
    with pytest.raises(SchemaError, match="linked_issue"):
        validate_evidence(e)


@pytest.mark.parametrize("assoc,expected", [
    ("OWNER", True),
    ("MEMBER", True),
    ("COLLABORATOR", True),
    ("CONTRIBUTOR", False),
    ("NONE", False),
    ("FIRST_TIME_CONTRIBUTOR", False),
])
def test_is_maintainer(assoc, expected):
    assert is_maintainer(assoc) is expected


def test_parse_iso_handles_z_suffix():
    dt = parse_iso("2026-12-10T09:00:00Z")
    assert dt.tzinfo is not None
    assert dt.year == 2026 and dt.month == 12 and dt.day == 10
