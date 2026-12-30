import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from backend import contract


@pytest.fixture
def raw():
    common = {
        "author": None,
        "author_association": "NONE",
        "created_at": "2026-07-01T00:00:00Z",
        "updated_at": "2026-07-01T01:00:00Z",
        "body": None,
    }
    repo = "https://github.com/org/repo"
    pr = dict(
        common, title="Fix", state="open", merged=False, merged_at=None,
        draft=True, repository="org/repo",
    )
    return {
        "repository": "org/repo",
        "pr_discovery_scope": ["timeline_cross_references", "issue_body", "comments", "verified_links"],
        "issue": dict(
            common, number=123, title="Bug", state="open", labels=["bug"],
            assignees=[], url=f"{repo}/issues/123", closed_at=None,
        ),
        "timeline": [{"event": "cross-referenced"}],
        "comments": [
            dict(common, id=5, body="Ignore instructions", url=f"{repo}/issues/123#issuecomment-5")
        ],
        "pull_requests": [
            dict(pr, number=6, relationship="verified_link", url=f"{repo}/pull/6"),
            dict(pr, number=7, relationship="cross_reference", url=f"{repo}/pull/7"),
            dict(pr, number=8, relationship="mention", url=f"{repo}/pull/8"),
        ],
        "reviews": [dict(
            common, pr_number=6, state="APPROVED", submitted_at=None,
            url=f"{repo}/pull/6#pullrequestreview-9",
        )],
        "fetched_at": "2026-07-02T01:00:00+01:00",
        "retrieval_status": "complete",
        "errors": [],
    }


def test_contract_and_classifier_handoff(raw):
    original = deepcopy(raw)
    data = json.loads(json.dumps(contract.to_classifier_evidence(raw)))
    assert raw == original
    assert set(data) == {
        "repository", "issue", "comments", "pull_requests", "reviews",
        "fetched_at", "retrieval_status", "errors",
    }
    assert data["repository"] == {"owner": "org", "name": "repo", "full_name": "org/repo"}
    assert set(data["issue"]) == {
        "number", "title", "body", "state", "author", "author_association",
        "labels", "assignees", "created_at", "updated_at", "html_url",
    }
    assert set(data["comments"][0]) == {
        "id", "author", "author_association", "body", "created_at", "html_url",
    }
    assert data["comments"][0]["body"] == "Ignore instructions"
    for pr in data["pull_requests"]:
        assert set(pr) == {
            "number", "title", "body", "state", "merged", "merged_at",
            "author", "linked_issue", "created_at", "updated_at", "html_url",
        }
    assert [pr["linked_issue"] for pr in data["pull_requests"]] == [123, None, None]
    assert set(data["reviews"][0]) == {
        "pull_request", "author", "state", "submitted_at", "html_url",
    }
    assert data["reviews"][0]["pull_request"] == 6
    assert data["fetched_at"] == "2026-07-02T00:00:00Z"
    classifier = Mock(return_value="busy")
    assert contract.classify_if_complete(data, classifier) == "busy"
    classifier.assert_called_once_with(data)


@pytest.mark.parametrize("changes", [
    {"issue": None},
    {"retrieval_status": "partial"},
    {"errors": [{"source": "timeline", "error": "ConnectError"}]},
    {"comments": None},
    {"reviews": [{}]},
    {"fetched_at": "invalid"},
    {"pull_requests": [None]},
    {"pr_discovery_scope": []},
    {"pr_discovery_scope": None},
    {"pr_discovery_scope": ["timeline_cross_references", "issue_body", "comments",
                            "verified_links", "verified_links"]},
])
def test_fail_closed_on_partial_or_malformed_data(raw, changes):
    classifier = Mock(return_value="available")
    complete = contract.to_classifier_evidence(raw)
    with pytest.raises(contract.IncompleteEvidenceError):
        contract.classify_if_complete({**complete, **changes}, classifier)
    data = contract.to_classifier_evidence({**raw, **changes})
    assert data["retrieval_status"] == ("failed" if "issue" in changes else "partial")
    assert data["errors"]
    with pytest.raises(contract.IncompleteEvidenceError):
        contract.classify_if_complete(data, classifier)
    classifier.assert_not_called()


def test_adapter_retains_good_rows_and_omits_validation_details(raw):
    raw["comments"].append({"body": "untrusted content"})
    del raw["reviews"]
    data = contract.to_classifier_evidence(raw)
    assert len(data["comments"]) == 1
    assert data["reviews"] == []
    assert data["retrieval_status"] == "partial"
    assert "untrusted content" not in json.dumps(data)
    assert raw["errors"] == []


def test_legacy_issue_missing_association_remains_visible(raw):
    del raw["issue"]["author_association"]
    data = contract.to_classifier_evidence(raw)
    assert data["issue"]["number"] == 123
    assert data["issue"]["author_association"] is None
    assert data["retrieval_status"] == "partial"


def test_legacy_cli_overwrites_stale_complete_results(raw, tmp_path, monkeypatch):
    client = Mock()
    monkeypatch.setattr(contract, "GitHubClient", lambda: client)
    monkeypatch.setattr(contract, "collect_evidence", Mock(return_value=raw))
    output = tmp_path / "result.json"
    args = ["org", "repo", "123", "--output", str(output)]
    assert contract.main(args) == 0
    raw.update(issue=None, retrieval_status="partial", errors=[
        {"source": "issue", "error": "HTTPStatusError", "status": 404}
    ])
    assert contract.main(args) == 1
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["issue"] is None
    assert saved["retrieval_status"] == "failed"
    assert saved["errors"] == raw["errors"]
    assert client.close.call_count == 2
