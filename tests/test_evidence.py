from unittest.mock import Mock

import httpx
import pytest

from backend.evidence import collect_evidence


@pytest.mark.parametrize(
    "owner,repo,issue_number",
    [
        ("example-org", "python-app", 12),
        ("example-user", "react-app", 245),
        ("example-team", "rust-library", 901)
    ]
)
def test_collect_any_issue(owner, repo, issue_number):
    client = Mock()

    client.get.return_value = {
        "number": issue_number,
        "title": "Example bug",
        "comments": 1,
        "body": "Bug description",
        "state": "open",
        "user": {"login": "reporter"},
        "author_association": "NONE",
        "labels": [{"name": "bug"}],
        "assignees": [],
        "html_url": f"https://github.com/{owner}/{repo}/issues/{issue_number}",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        "closed_at": None
    }

    def paginated(endpoint):
        if endpoint.endswith("/comments"):
            return [{
                "id": 1,
                "user": {"login": "contributor"},
                "author_association": "CONTRIBUTOR",
                "body": "I can help with this issue.",
                "html_url": f"https://github.com/{owner}/{repo}/issues/{issue_number}#issuecomment-1",
                "created_at": "2026-01-02T00:00:00Z",
                "updated_at": "2026-01-02T00:00:00Z"
            }]

        return []

    client.get_paginated.side_effect = paginated

    result = collect_evidence(
        client, owner, repo, issue_number
    )

    client.get.assert_called_once_with(
        f"/repos/{owner}/{repo}/issues/{issue_number}"
    )

    assert result["repository"] == f"{owner}/{repo}"
    assert result["issue"]["number"] == issue_number
    assert len(result["comments"]) == 1
    assert result["retrieval_status"] == "partial"
    assert result["errors"] == [{"source": "verified_links", "error": "MissingVerifiedLinkCoverage"}]


def test_partial_api_failure():
    client = Mock()
    client.get.side_effect = httpx.ConnectError("Network error")

    result = collect_evidence(
        client, "any-owner", "any-repo", 42
    )

    assert result["retrieval_status"] == "failed"
    assert result["issue"] is None
    assert len(result["errors"]) == 1
