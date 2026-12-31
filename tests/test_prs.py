import json
from unittest.mock import Mock

import httpx
import pytest

from backend.evidence import collect_evidence
from backend.pull_requests import MAX_CANDIDATES, find_referenced_prs


def issue(repo, number, body=None):
    return dict(number=number, title="Bug", body=body, state="open", labels=[], comments=0,
                assignees=[], user=None, author_association="NONE",
                html_url=f"https://github.com/{repo}/issues/{number}",
                created_at="2026-01-01T00:00:00Z", updated_at="2026-01-02T00:00:00Z",
                closed_at=None)


def pull(repo, number, *, merged=False, draft=False):
    data = issue(repo, number)
    data.update(base={"repo": {"full_name": repo}}, merged=merged, draft=draft,
                state="closed" if merged else "open",
                merged_at=data["updated_at"] if merged else None,
                html_url=f"https://github.com/{repo}/pull/{number}")
    return data


def event(repo, number, private=False):
    return {"event": "cross-referenced", "source": {"issue": {
        "repository": {"private": private},
        "pull_request": {"url": f"https://api.github.com/repos/{repo}/pulls/{number}"}
    }}}


def links(more=False):
    return {"data": {"repository": {"visibility": "PUBLIC", "issue": {
        "url": "https://github.com/lib/core/issues/7",
        "closedByPullRequestsReferences": {
            "pageInfo": {"hasNextPage": more}, "totalCount": 2,
            "nodes": [{"number": 5, "repository": {"visibility": "PUBLIC",
                                                    "nameWithOwner": "lib/core"}},
                      {"number": 6, "repository": {"visibility": "PRIVATE",
                                                    "nameWithOwner": "secret/org"}}]
        }
    }}}}


def test_cross_repo_dedup_verified_draft_reviews():
    client = Mock(authenticated=True)
    client.graphql.return_value = links()
    responses = {
        "/repos/lib/core/issues/7": issue("lib/core", 7, "https://github.com/LIB/core/pull/5 #7 #9"),
        "/repos/lib/core/issues/9": issue("lib/core", 9),
        "/repos/lib/core/pulls/5": pull("lib/core", 5, merged=True),
        "/repos/ext/pkg/pulls/5": pull("ext/pkg", 5, draft=True),
    }
    client.get.side_effect = responses.__getitem__
    client.get_paginated.side_effect = [
        [dict(id=11, body="ext/pkg#5 and https://github.com/lib/core/pull/5/files",
              created_at="2026-01-01T00:00:00Z", updated_at=None,
              html_url="https://github.com/lib/core/issues/7#issuecomment-11",
              author_association="MEMBER")],
        [event("ext/pkg", 5), event("lib/core", 5), event("secret/org", 3, private=True)],
        [dict(id=9, state="APPROVED", body="", submitted_at="2026-01-02T00:00:00Z",
              html_url="https://github.com/lib/core/pull/5#pullrequestreview-9"),
         dict(id=12, state="PENDING", body="secret")],
        [],
    ]
    result = collect_evidence(client, "lib", "core", 7)
    assert result["retrieval_status"] == "partial"
    assert {"source": "verified_links", "error": "UnavailableLinkedPR"} in result["errors"]
    assert any(e["source"] == "timeline_reference" for e in result["errors"])
    assert "secret" not in json.dumps(result)
    assert client.get.call_count == 4
    assert "includeClosedPrs: true" in client.graphql.call_args.args[0]
    first, second = result["pull_requests"]
    assert first["relationship"] == "verified_link" and first["merged"]
    assert first["sources"] == ["comment:11", "issue_body", "timeline", "verified_links"]
    assert second["relationship"] == "cross_reference" and second["draft"]
    assert second["sources"] == ["comment:11", "timeline"]
    review, = result["reviews"]
    assert (review["repository"], review["pr_number"]) == ("lib/core", 5)


def test_partial_failure_does_not_lose_other_prs():
    client = Mock(authenticated=True)
    client.graphql.return_value = {"errors": [{"message": "private"}]}
    failure = httpx.HTTPStatusError("private", request=httpx.Request("GET", "https://api.github.com"),
                                    response=httpx.Response(404))
    client.get.side_effect = [
        issue("a/b", 3, "https://github.com/x/y/pull/1 x/y#2"),
        failure, {"number": 2, "pull_request": {}}, pull("x/y", 2)
    ]
    client.get_paginated.side_effect = [[], httpx.ReadTimeout("private"), httpx.ConnectError("private")]
    result = collect_evidence(client, "a", "b", 3)
    assert result["retrieval_status"] == "partial"
    assert result["pull_requests"][0]["relationship"] == "number_reference"
    assert any(err.get("status") == 404 for err in result["errors"])
    assert "private" not in json.dumps(result)
    assert result["errors"][-1]["source"] == "reviews:x/y#2"


def test_invalid_timeline_no_foreign_request():
    client = Mock()
    bad = event("evil/user", 1)
    bad["source"]["issue"]["pull_request"]["url"] = "https://evil.test/repos/a/b/pulls/5"
    with pytest.raises(ValueError):
        find_referenced_prs(client, [bad])
    client.get.assert_not_called()


def test_bounded_text_references():
    client = Mock(authenticated=False)
    errors = []
    body = " ".join(f"https://github.com/a/b/pull/{i}" for i in range(1, 100))
    client.get.side_effect = lambda path: pull("a/b", int(path.split("/")[-1]))
    prs = find_referenced_prs(client, [], target=("a", "b", 200), body=body, errors=errors)
    assert len(prs) == client.get.call_count == MAX_CANDIDATES
    assert errors[0]["error"] == "CandidateLimitExceeded"
    assert all(pr["relationship"] == "pr_url" for pr in prs)


def test_graphql_limit_still_retains_link():
    client = Mock(authenticated=True)
    errors = []
    client.graphql.return_value = links(more=True)
    client.get.return_value = pull("lib/core", 5)
    prs = find_referenced_prs(client, [], target=("lib", "core", 7), errors=errors)
    assert prs[0]["relationship"] == "verified_link"
    assert errors[0]["error"] == "LinkLimitExceeded"
