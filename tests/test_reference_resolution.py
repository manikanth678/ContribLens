"""Offline boundary tests for ambiguous numbers, typed PRs and public sources."""

import json

import httpx
import pytest

from backend import retriever
from backend.github_client import GitHubClient
from engine.classifier import classify_if_complete
from tests.test_retriever import NOW, comment, github, issue


@pytest.fixture
def lookup(monkeypatch, github):
    # Reuse the offline credentials and capture clock from the retriever tests.
    calls = []
    root = "/repos/org/lib/issues/12"
    discussion = {"number": 42, "url": "https://github.com/other/pkg/discussions/42"}
    public = {"nameWithOwner": "other/pkg", "visibility": "PUBLIC", "discussion": discussion}
    responses = {
        "/repos/org/lib": {"private": False, "full_name": "org/lib"},
        "/repos/other/pkg": {"private": False, "full_name": "other/pkg"},
        root: dict(issue("org/lib", 12), body="See other/pkg#42"),
        root + "/comments": [],
        root + "/timeline": [],
        "IssueLinks": {"data": {"repository": {"visibility": "PUBLIC", "issue": {
            "url": "https://github.com/org/lib/issues/12",
            "closedByPullRequestsReferences": {
                "nodes": [], "pageInfo": {"hasNextPage": False}, "totalCount": 0,
            }
        }}}},
        "DiscussionReference": {"data": {"repository": public}},
        "/repos/other/pkg/issues/42": httpx.Response(404),
    }

    def handle(request):
        key = request.url.path
        if key == "/graphql":
            payload = json.loads(request.content)
            key = payload["query"].split()[1].split("(")[0]
            if key == "DiscussionReference":
                owner, repo = ("org", "lib") if "/repos/org/lib/issues/42" in responses else ("other", "pkg")
                assert payload["variables"] == {"owner": owner, "repo": repo, "number": 42}
        calls.append(key)
        value = responses[key]
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, httpx.Response) else httpx.Response(200, json=value)

    monkeypatch.setattr(retriever, "GitHubClient", lambda: GitHubClient(transport=httpx.MockTransport(handle)))
    return responses, public, calls


def test_positive_public_discussion_resolves_only_ambiguous_reference(lookup):
    routes, public, calls = lookup
    data = retriever.retrieve_evidence("org/lib", 12)
    assert data["retrieval_status"] == "complete" and data["errors"] == []
    assert data["verified_discussions"] == [public["discussion"]["url"]]
    assert not data["pull_requests"]
    assert calls[-2:] == ["/repos/other/pkg/issues/42", "DiscussionReference"]
    result = classify_if_complete(data, now=NOW)
    assert result["status"] == "green"
    assert public["discussion"]["url"] in result["evidence_urls"]


def test_same_repository_discussion_is_verified_once_and_cannot_clear_a_linked_pr(lookup):
    routes, public, calls = lookup
    routes["/repos/org/lib/issues/12"]["body"] = "See #42 and Org/Lib#42."
    routes["/repos/org/lib/issues/42"] = httpx.Response(404)
    public.update(nameWithOwner="Org/Lib")
    public["discussion"]["url"] = "https://github.com/Org/Lib/discussions/42"
    links = routes["IssueLinks"]["data"]["repository"]["issue"]["closedByPullRequestsReferences"]
    links.update(totalCount=1, nodes=[{
        "number": 55, "repository": {"nameWithOwner": "org/lib", "visibility": "PUBLIC"},
    }])
    path = "/repos/org/lib/pulls/55"
    routes[path] = dict(issue("org/lib", 55), html_url="https://github.com/org/lib/pull/55",
                        base={"repo": {"full_name": "org/lib"}}, merged=False, merged_at=None, draft=False)
    routes[path + "/reviews"] = []
    data = retriever.retrieve_evidence("org/lib", 12)
    assert data["retrieval_status"] == "complete" and calls.count("DiscussionReference") == 1
    assert data["verified_discussions"] == [public["discussion"]["url"]]
    assert [p["linked_issue"] for p in data["pull_requests"]] == [12]
    assert classify_if_complete(data, now=NOW)["status"] == "red"


@pytest.mark.parametrize("query", ["IssueLinks", "DiscussionReference"])
@pytest.mark.parametrize("bad_errors", [None, False, {}, ""])
def test_malformed_graphql_errors_cannot_establish_coverage(lookup, query, bad_errors):
    routes, _, _ = lookup
    routes[query]["errors"] = bad_errors
    data = retriever.retrieve_evidence("org/lib", 12)
    assert data["retrieval_status"] == "partial"
    assert classify_if_complete(data, now=NOW)["status"] == "gray"
    if query == "IssueLinks":
        assert "verified_links" not in data["pr_discovery_scope"]
    else:
        assert not data.get("verified_discussions")
        assert any(e.get("status") == 404 for e in data["errors"])


@pytest.mark.parametrize("method,base,suffix", [
    ("POST", "https://api.github.com", ""),
    ("GET", "https://example.org", ""),
    ("GET", "https://api.github.com", "?page=2"),
])
def test_discussion_fallback_requires_the_exact_secondary_request(lookup, method, base, suffix):
    routes, _, calls = lookup
    path = "/repos/other/pkg/issues/42"
    request = httpx.Request(method, base + path + suffix)
    routes[path] = httpx.HTTPStatusError("missing", request=request, response=httpx.Response(404))
    data = retriever.retrieve_evidence("org/lib", 12)
    assert "DiscussionReference" not in calls
    assert data["retrieval_status"] == "partial" and classify_if_complete(data, now=NOW)["status"] == "gray"


@pytest.mark.parametrize("visibility", ["PRIVATE", "INTERNAL"])
def test_private_root_during_discussion_verification_discards_previous_results(lookup, visibility):
    routes, public, _ = lookup
    root = "/repos/org/lib/issues/12"
    routes[root].update(body="sensitive-root #42", comments=1)
    routes[root + "/comments"] = [comment("org/lib", 12, 4, "sensitive-comment")]
    routes["/repos/org/lib/issues/42"] = httpx.Response(404)
    public.update(nameWithOwner="org/lib", visibility=visibility)
    routes["DiscussionReference"]["errors"] = [{"message": "sensitive-diagnostic"}]
    data = retriever.retrieve_evidence("org/lib", 12)
    assert data["retrieval_status"] == "failed" and data["issue"] is None
    assert not data["comments"] and "sensitive-" not in json.dumps(data)
    assert data["errors"][-1] == {"source": "repository", "error": "PublicRepositoryError"}


@pytest.mark.parametrize("problem", [
    "private", "different-repo", "wrong-number", "wrong-url", "absent", "partial",
    "missing", "rate-limit", "timeout",
])
def test_unconfirmed_discussion_preserves_secondary_404(lookup, problem):
    routes, public, _ = lookup
    if problem == "private":
        public["visibility"] = "PRIVATE"
    elif problem == "different-repo":
        public["nameWithOwner"] = "org/lib"
    elif problem == "wrong-number":
        public["discussion"]["number"] = 43
    elif problem == "wrong-url":
        public["discussion"]["url"] = "https://example.org/other/pkg/discussions/42"
    elif problem == "absent":
        public["discussion"] = None
    elif problem == "partial":
        routes["DiscussionReference"]["errors"] = [{"message": "do not expose"}]
    elif problem == "missing":
        routes["DiscussionReference"] = {}
    elif problem == "rate-limit":
        routes["DiscussionReference"] = httpx.Response(429)
    else:
        routes["DiscussionReference"] = httpx.ReadTimeout("do not expose")
    data = retriever.retrieve_evidence("org/lib", 12)
    assert data["retrieval_status"] == "partial" and not data.get("verified_discussions")
    assert any(e["status"] == 404 for e in data["errors"] if e["source"].startswith("pull_request"))
    assert "do not expose" not in str(data)
    assert classify_if_complete(data, now=NOW)["status"] == "gray"
    if problem == "rate-limit":
        assert any(e["error"] == "GitHubRateLimitError" for e in data["errors"])


@pytest.mark.parametrize("source", ["root", "preflight", "explicit", "timeline", "verified", "pr", "forbidden"])
def test_discussion_lookup_never_overrides_stronger_evidence_or_errors(lookup, source):
    routes, _, calls = lookup
    root = "/repos/org/lib/issues/12"
    routes["/repos/other/pkg/pulls/42"] = httpx.Response(404)
    if source == "root":
        routes[root] = httpx.Response(404)
    elif source == "preflight":
        routes["/repos/other/pkg"] = httpx.Response(404)
    elif source == "explicit":
        routes[root]["body"] += " https://github.com/other/pkg/pull/42"
    elif source == "timeline":
        routes[root + "/timeline"] = [{"event": "cross-referenced", "source": {"issue": {
            "pull_request": {"url": "https://api.github.com/repos/other/pkg/pulls/42"}
        }}}]
    elif source == "verified":
        connection = routes["IssueLinks"]["data"]["repository"]["issue"]["closedByPullRequestsReferences"]
        connection.update(totalCount=1, nodes=[{
            "number": 42, "repository": {"nameWithOwner": "other/pkg", "visibility": "PUBLIC"}
        }])
    elif source == "pr":
        routes["/repos/other/pkg/issues/42"] = {"number": 42, "pull_request": {}}
    else:
        routes["/repos/other/pkg/issues/42"] = httpx.Response(403)
    data = retriever.retrieve_evidence("org/lib", 12)
    assert "DiscussionReference" not in calls
    assert data["retrieval_status"] == ("failed" if source == "root" else "partial")
    assert data["errors"] and classify_if_complete(data, now=NOW)["status"] == "gray"


def test_repository_404_is_not_root_issue_404(github):
    routes, _, _, _ = github()
    routes["/repos/acme/widget"] = httpx.Response(404)
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["errors"] == [{"source": "repository", "error": "HTTPStatusError", "status": 404}]


@pytest.mark.parametrize("url", [
    None, "https://github.com/acme/widget/issues/24", "https://github.com/other/widget/issues/23",
])
def test_verified_link_query_must_describe_the_requested_issue(github, url):
    routes, _, _, calls = github()
    routes["/graphql"]["data"]["repository"]["issue"]["url"] = url
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] == "partial" and not data["pull_requests"]
    assert "verified_links" not in data["pr_discovery_scope"]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"
    assert calls[-1] == "/graphql"


@pytest.mark.parametrize("ids", [[1, 1], [1, 2]])
def test_duplicate_or_extra_comments_make_retrieval_inconsistent(github, ids):
    routes, path, _, _ = github()
    routes[path]["comments"] = 1
    routes[path + "/comments"] = [comment("acme/widget", 23, cid) for cid in ids]
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] == "partial"
    assert classify_if_complete(data, now=NOW)["status"] == "gray"
