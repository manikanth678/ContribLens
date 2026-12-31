"""Exercise the PR #3 boundary with real HTTP parsing, collection and classification."""

import json
from datetime import UTC, datetime
from functools import partial

import httpx
import pytest

from backend import retriever
from backend.github_client import GitHubClient
from cli import investigate
from cli.__main__ import _run
from engine.classifier import classify_if_complete
from engine.schema import validate_evidence

NOW = datetime(2026, 3, 2, tzinfo=UTC)
STAMP = "2026-03-01T00:00:00Z"


def issue(slug, number):
    return dict(number=number, title="Example", state="open", body=None,
                created_at=STAMP, updated_at=STAMP, closed_at=None,
                user={"login": "writer"}, author_association="NONE",
                labels=[], assignees=[], comments=0,
                html_url=f"https://github.com/{slug}/issues/{number}")


def comment(slug, number, cid, body="Thanks"):
    return dict(id=cid, body=body, user={"login": "helper"},
                created_at=STAMP, updated_at=STAMP, author_association="MEMBER",
                html_url=f"https://github.com/{slug}/issues/{number}#issuecomment-{cid}")


def next_page(path, items):
    link = f'<https://api.github.com{path}?page=2>; rel="next"'
    return httpx.Response(200, json=items, headers={"Link": link})


@pytest.fixture
def github(monkeypatch):
    class CaptureClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr("backend.evidence.datetime", CaptureClock)
    monkeypatch.setattr("backend.github_client.load_dotenv", lambda: None)
    monkeypatch.setenv("GITHUB_TOKEN", "mock-only")
    monkeypatch.setattr(investigate, "classify_if_complete", partial(classify_if_complete, now=NOW))

    def setup(slug="acme/widget", number=23, max_pages=10):
        path = f"/repos/{slug}/issues/{number}"
        connection = {"pageInfo": {"hasNextPage": False}, "nodes": [], "totalCount": 0}
        routes = {
            f"/repos/{slug}": {"full_name": slug, "private": False},
            path: issue(slug, number),
            path + "/comments": [],
            path + "/timeline": [],
            "/graphql": {"data": {"repository": {"visibility": "PUBLIC", "issue": {
                "url": f"https://github.com/{slug}/issues/{number}",
                "closedByPullRequestsReferences": connection}}}},
        }
        calls = []

        def handle(request):
            assert request.url.host == "api.github.com"
            key = request.url.path
            if key == "/graphql":
                assert request.method == "POST"
                query = json.loads(request.content)
                assert "closedByPullRequestsReferences" in query["query"]
                assert query["variables"]["number"] == number
            else:
                assert request.method == "GET"
            if "page" in request.url.params:
                key += "?page=" + request.url.params["page"]
            calls.append(key)
            assert key in routes, key
            value = routes[key]
            return value if isinstance(value, httpx.Response) else httpx.Response(200, json=value)

        def client():
            return GitHubClient(transport=httpx.MockTransport(handle), max_pages=max_pages)

        monkeypatch.setattr(retriever, "GitHubClient", client)
        return routes, path, connection, calls

    return setup


def run_cli(capsys, slug, number, exit_code):
    assert _run(["investigate", f"https://github.com/{slug}/issues/{number}", "--json"]) == exit_code
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("slug,number", [("acme/widget", 23), ("other-org/rust.lib", 4097)])
def test_complete_cli(github, capsys, slug, number):
    routes, path, _, calls = github(slug, number)
    routes[path]["comments"] = 2
    comments = path + "/comments"
    routes[comments] = next_page(comments, [comment(slug, number, 1)])
    routes[comments + "?page=2"] = [comment(slug, number, 2)]
    data = retriever.retrieve_evidence(slug, number)
    validate_evidence(data)
    assert data["issue"]["body"] == ""
    assert data["issue"]["closed_at"] is None
    assert [c["id"] for c in data["comments"]] == [1, 2]
    assert data["retrieval_status"] == "complete" and not data["errors"]
    assert calls.count("/graphql") == 1
    assert run_cli(capsys, slug, number, 0)["status"] == "green"


@pytest.mark.parametrize("status", [404, 403, 429])
def test_failed_issue_has_no_invented_evidence(github, capsys, status):
    routes, path, _, calls = github()
    headers = {"Retry-After": "120"} if status != 404 else {}
    routes[path] = httpx.Response(status, headers=headers)
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["issue"] is None and data["retrieval_status"] == "failed"
    assert data["errors"][0]["status"] == status
    if status != 404:
        assert data["errors"][0]["error"] == "GitHubRateLimitError"
    assert calls == ["/repos/acme/widget", path]
    result = run_cli(capsys, "acme/widget", 23, 2)
    assert result["status"] == "gray" and str(status) in str(result["reasons"])


@pytest.mark.parametrize("failure", ["limit", "429", "missing-link", "duplicate"])
def test_incomplete_comments_keep_prior_page(github, capsys, failure):
    routes, path, _, _ = github(max_pages=1 if failure == "limit" else 2)
    routes[path]["comments"] = 2
    comments = path + "/comments"
    items = [comment("acme/widget", 23, 10)]
    routes[comments] = items if failure == "missing-link" else next_page(comments, items)
    routes[comments + "?page=2"] = (
        items if failure == "duplicate" else httpx.Response(429, headers={"Retry-After": "90"})
    )
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] == "partial"
    assert data["comments"][0]["id"] == 10
    expected = {"limit": "PaginationLimitError", "429": "GitHubRateLimitError",
                "missing-link": "IncompleteCommentCount", "duplicate": "IncompleteCommentCount"}
    assert any(e["error"] == expected[failure] for e in data["errors"])
    assert run_cli(capsys, "acme/widget", 23, 2)["status"] == "gray"


def test_missing_author_is_not_invented(github, capsys):
    routes, path, _, _ = github()
    routes[path]["user"] = None
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["issue"]["author"] is None
    assert data["errors"] == [{"source": "issue", "error": "MissingAuthorMetadata"}]
    assert run_cli(capsys, "acme/widget", 23, 2)["status"] == "gray"


def test_candidate_limit_cannot_produce_green(github, capsys):
    routes, path, _, _ = github()
    routes[path]["body"] = " ".join(f"#{n}" for n in range(1, 22))
    for n in range(1, 21):
        routes[f"/repos/acme/widget/issues/{n}"] = issue("acme/widget", n)
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["pull_requests"] == []
    assert data["errors"][0]["error"] == "CandidateLimitExceeded"
    assert run_cli(capsys, "acme/widget", 23, 2)["status"] == "gray"


@pytest.mark.parametrize("failure", ["anonymous", "graphql", "truncated", "invalid", "missing"])
def test_no_green_without_verified_coverage(github, monkeypatch, capsys, failure):
    routes, _, connection, calls = github()
    if failure == "anonymous":
        monkeypatch.delenv("GITHUB_TOKEN")
    elif failure == "graphql":
        routes["/graphql"]["errors"] = [{"message": "do not echo"}]
    elif failure == "truncated":
        connection["pageInfo"]["hasNextPage"] = True
    elif failure == "invalid":
        connection["pageInfo"]["hasNextPage"] = None
    else:
        del connection["nodes"]
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] == "partial"
    assert data["errors"][0]["source"] == "verified_links"
    assert "do not echo" not in json.dumps(data)
    assert ("/graphql" in calls) == (failure != "anonymous")
    assert run_cli(capsys, "acme/widget", 23, 2)["status"] == "gray"


def test_cross_repo_same_number_provenance_and_verified_link(github, capsys):
    routes, path, connection, calls = github()
    connection["nodes"].append({
        "number": 7, "repository": {"visibility": "PUBLIC", "nameWithOwner": "lib/core"}
    })
    connection["totalCount"] = 1
    routes[path]["body"] = "See https://github.com/ext/util/pull/7"
    routes[path]["comments"] = 1
    routes[path + "/comments"] = [comment("acme/widget", 23, 15, "ext/util#7")]
    timeline = path + "/timeline"
    routes[timeline] = next_page(timeline, [{"event": "labeled"}])
    routes[timeline + "?page=2"] = [{"event": "cross-referenced", "source": {
        "issue": {"pull_request": {"url": "https://api.github.com/repos/ext/util/pulls/7"}}
    }}]
    for slug in ("lib/core", "ext/util"):
        routes[f"/repos/{slug}"] = {"private": False, "full_name": slug}
        pr_path = f"/repos/{slug}/pulls/7"
        url = f"https://github.com/{slug}/pull/7"
        routes[pr_path] = dict(issue(slug, 7), base={"repo": {"full_name": slug}},
                               html_url=url, merged=False, merged_at=None, draft=True)
        routes[pr_path + "/reviews"] = [
            dict(id=18, state="APPROVED", user={"login": "reviewer"}, body="OK",
                 submitted_at=STAMP, html_url=url + "#pullrequestreview-18")
        ]
    data = retriever.retrieve_evidence("acme/widget", 23)
    validate_evidence(data)
    assert data["retrieval_status"] == "complete"
    linked, mentioned = data["pull_requests"]
    assert linked["linked_issue"] == 23 and linked["relationship"] == "verified_link"
    assert linked["body"] == "" and linked["draft"]
    assert mentioned["linked_issue"] is None and mentioned["relationship"] == "cross_reference"
    assert mentioned["sources"] == ["comment:15", "issue_body", "timeline"]
    assert [r["repository"] for r in data["reviews"]] == ["lib/core", "ext/util"]
    assert calls.count("/repos/ext/util/pulls/7") == 1
    result = run_cli(capsys, "acme/widget", 23, 0)
    assert result["status"] == "red"
    assert result["evidence_urls"] == [data["issue"]["html_url"], linked["html_url"]]

    routes["/repos/ext/util/pulls/7/reviews"] = httpx.Response(404)
    partial_data = retriever.retrieve_evidence("acme/widget", 23)
    assert partial_data["errors"][0]["source"] == "reviews:ext/util#7"
    assert len(partial_data["reviews"]) == 1
    assert run_cli(capsys, "acme/widget", 23, 2)["status"] == "gray"


@pytest.mark.parametrize("response", [
    httpx.Response(200, content=b"{"), httpx.Response(200, content=b""),
    httpx.Response(401), httpx.Response(403), httpx.Response(206, json={}),
    httpx.Response(302, headers={"location": "https://elsewhere.invalid/private"}),
])
def test_invalid_root_fails_all_exports(github, response):
    from backend.evidence import collect_evidence
    from backend.contract import to_classifier_evidence

    routes, path, _, calls = github()
    routes[path] = response
    client = retriever.GitHubClient()
    try:
        raw = collect_evidence(client, "acme", "widget", 23)
    finally:
        client.close()
    assert calls == ["/repos/acme/widget", path]
    for data in [raw, to_classifier_evidence(raw)]:
        assert data["retrieval_status"] == "failed"
        assert data["issue"] is None and data["errors"][0]["source"] == "issue"
        assert classify_if_complete(data, now=NOW)["status"] == "gray"


def test_incomplete_graphql_page_keeps_links(github):
    routes, _, connection, _ = github()
    connection["nodes"] = [{"number": 72, "repository": {
        "visibility": "PUBLIC", "nameWithOwner": "acme/widget"}}]
    del connection["pageInfo"]
    routes["/repos/acme/widget/pulls/72"] = dict(
        issue("acme/widget", 72), base={"repo": {"full_name": "acme/widget"}},
        html_url="https://github.com/acme/widget/pull/72", merged=False, merged_at=None,
        draft=False, author_association="MEMBER")
    routes["/repos/acme/widget/pulls/72/reviews"] = []
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] == "partial"
    assert data["pull_requests"][0]["linked_issue"] == 23
    assert data["pull_requests"][0]["author_association"] == "MEMBER"
    assert "verified_links" not in data["pr_discovery_scope"]


def test_private_timeline_metadata_is_not_exported(github):
    from backend.evidence import collect_evidence

    routes, path, _, _ = github()
    routes[path + "/timeline"] = [{"event": "cross-referenced", "source": {
        "issue": {"repository": {"private": True}, "title": "sensitive"}},
        "actor": {"login": "sensitive"}, "html_url": "https://github.com/sensitive/project"}]
    client = retriever.GitHubClient()
    try:
        raw = collect_evidence(client, "acme", "widget", 23)
    finally:
        client.close()
    assert "sensitive" not in json.dumps(raw)
    assert raw["retrieval_status"] == "partial"


@pytest.mark.parametrize("field,value", [
    ("created_at", "not-a-date"), ("updated_at", "2026-03-01"),
    ("assignees", [{"login": ""}]), ("title", ""), ("closed_at", "n/a"),
])
def test_malformed_root_fields_cannot_claim_success(github, field, value):
    routes, path, _, _ = github()
    routes[path][field] = value
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] != "complete" and data["errors"]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"


@pytest.mark.parametrize("field,value", [
    ("state", "unknown"), ("submitted_at", None), ("user", None),
    ("html_url", "https://github.com/bad/other/pull/72#pullrequestreview-5"),
])
def test_malformed_review_cannot_claim_success(github, field, value):
    routes, path, _, _ = github()
    routes[path]["body"] = "https://github.com/acme/widget/pull/72"
    pull = "/repos/acme/widget/pulls/72"
    routes[pull] = dict(issue("acme/widget", 72), base={"repo": {"full_name": "acme/widget"}},
                        html_url="https://github.com/acme/widget/pull/72", merged=False,
                        merged_at=None, draft=False)
    row = dict(id=5, state="APPROVED", user={"login": "peer"}, body="OK", submitted_at=STAMP,
               html_url="https://github.com/acme/widget/pull/72#pullrequestreview-5")
    row[field] = value
    routes[pull + "/reviews"] = [row]
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] == "partial" and data["errors"]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"


@pytest.mark.parametrize("change", ["assignees", "labels", "timeline", "totalCount"])
def test_missing_or_truncated_inputs_cannot_report_green(github, change):
    routes, path, connection, _ = github()
    if change == "timeline":
        routes[path + "/timeline"] = [{"event": "cross-referenced", "source": {"issue": {}}}]
    elif change == "totalCount":
        connection["totalCount"] = 3
    else:
        routes[path][change] = {}
    data = retriever.retrieve_evidence("acme/widget", 23)
    assert data["retrieval_status"] != "complete" and data["errors"]
    assert classify_if_complete(data, now=NOW)["status"] == "gray"
