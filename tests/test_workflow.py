import json
from unittest.mock import Mock

import httpx
import pytest

from backend import __main__ as cli
from backend.github_client import GitHubClient, GitHubRateLimitError


@pytest.fixture
def connect(monkeypatch):
    monkeypatch.setattr("backend.github_client.load_dotenv", lambda: None)
    monkeypatch.setenv("GITHUB_TOKEN", "test-only")
    monkeypatch.setattr("backend.github_client.time.sleep", Mock())
    clients = []

    def create(handler, **kwargs):
        client = GitHubClient(transport=httpx.MockTransport(handler), **kwargs)
        clients.append(client)
        return client

    yield create
    for client in clients:
        client.close()


def test_no_token_to_untrusted_host(connect):
    handler = Mock(return_value=httpx.Response(302, headers={"Location": "https://evil.test"}))
    client = connect(handler)
    for url in ("https://api.github.com@evil.test", "//evil.test", "http://api.github.com/",
                "/../repos/name", "https://evil.test", "https://api.github.com\\@evil.test"):
        with pytest.raises(ValueError):
            client.get(url)
    handler.assert_not_called()
    with pytest.raises(httpx.HTTPStatusError):
        client.get("/test")
    assert handler.call_count == 1
    assert handler.call_args.args[0].url.host == "api.github.com"


@pytest.mark.parametrize("headers", [
    {"Retry-After": "120"}, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "4102444800"}
])
def test_cooldown_stops_subsequent_requests(connect, headers):
    handler = Mock(return_value=httpx.Response(403, headers=headers))
    client = connect(handler)
    for _ in range(2):
        with pytest.raises(GitHubRateLimitError):
            client.get("/test")
    assert handler.call_count == 1


def test_short_retry_then_success(connect):
    handler = Mock(side_effect=[httpx.Response(429, headers={"Retry-After": "1"}),
                                httpx.Response(502), httpx.Response(200, json=[])])
    assert connect(handler).get("/test") == []
    assert handler.call_count == 3


@pytest.mark.parametrize("status,count", [(403, 1), (404, 1), (503, 3), (None, 3)])
def test_bounded_failures(connect, status, count):
    handler = Mock(side_effect=lambda req: httpx.Response(status))
    if status is None:
        handler.side_effect = httpx.ReadTimeout("timeout")
    with pytest.raises(httpx.HTTPError) as error:
        connect(handler).get("/test")
    assert not isinstance(error.value, GitHubRateLimitError)
    assert handler.call_count == count


@pytest.mark.parametrize("metadata", [
    {"private": True}, {"private": False, "visibility": "internal"}, {}
])
def test_nonpublic_issue_blocked_before_fetch(connect, metadata, monkeypatch, capsys):
    handler = Mock(return_value=httpx.Response(200, json={"full_name": "a/b", **metadata}))
    client = connect(handler)
    monkeypatch.setattr(cli, "GitHubClient", lambda: client)
    assert cli.main(["evidence", "a/b", "4"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["issue"] is None and result["retrieval_status"] == "failed"
    assert handler.call_count == 1
    assert handler.call_args.args[0].url.path == "/repos/a/b"


@pytest.mark.parametrize("pages", [1, 2])
def test_cli_export_paginated_evidence(connect, monkeypatch, tmp_path, pages):
    paths = []

    def handler(request):
        path = request.url.path
        paths.append(path)
        if path == "/repos/a/b":
            return httpx.Response(200, json={"full_name": "a/b", "private": False})
        if path == "/repos/a/b/issues/3":
            return httpx.Response(200, json=dict(
                number=3, title="Bug", body=None, user={"login": "reporter"}, author_association="NONE",
                labels=[], assignees=[],
                state="open", comments=2, created_at="2025-01-01T00:00:00Z", updated_at="2025-01-02T00:00:00Z",
                closed_at=None, html_url="https://github.com/a/b/issues/3"))
        if path == "/graphql":
            assert request.method == "POST"
            return httpx.Response(200, json={"data": {"repository": {
                "visibility": "PUBLIC", "issue": {"url": "https://github.com/a/b/issues/3",
                                                  "closedByPullRequestsReferences": {
                    "nodes": [], "totalCount": 0, "pageInfo": {"hasNextPage": False}}}}}})
        assert path.endswith(("/comments", "/timeline"))
        page = int(request.url.params.get("page", 1))
        link = f'<https://api.github.com{path}?page=2>; rel="next"'
        record = {"event": "labeled"} if path.endswith("/timeline") else dict(
            id=page, author_association="NONE", body="text", user={"login": "peer"},
            html_url=f"https://github.com/a/b/issues/3#issuecomment-{page}",
            created_at="2025-01-02T00:00:00Z", updated_at="2025-01-02T00:00:00Z")
        return httpx.Response(200, json=[record], headers={"Link": link} if page == 1 else {})

    client = connect(handler, max_pages=pages)
    monkeypatch.setattr(cli, "GitHubClient", lambda: client)
    output = tmp_path / "evidence.json"
    assert cli.main(["evidence", "https://github.com/a/b/issues/3",
                     "--output", str(output)]) == (1 if pages == 1 else 0)
    result = json.loads(output.read_text())
    assert paths.count("/repos/a/b") == 1
    assert paths.count("/repos/a/b/issues/3/timeline") == pages
    assert "test-only" not in output.read_text()
    if pages == 1:
        assert [c["id"] for c in result["comments"]] == [1]
        assert {e["source"] for e in result["errors"]} == {"timeline", "comments"}
    else:
        assert [c["id"] for c in result["comments"]] == [1, 2]
        assert result["retrieval_status"] == "complete"
