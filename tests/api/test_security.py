import asyncio
import json
import logging
import runpy
from unittest.mock import Mock

import httpx
import pytest

from api.models import Failure
from tests.api.conftest import ENDPOINT, REPO, ROOT, TOKEN, URL, investigate
from tests.test_evidence_reliability import add_pr

pytestmark = pytest.mark.anyio


async def test_local_entrypoint_disables_access_logs_and_forwarded_headers(monkeypatch):
    run = Mock()
    monkeypatch.setattr("uvicorn.run", run)
    runpy.run_module("api", run_name="__main__")
    run.assert_called_once()
    options = run.call_args.kwargs
    assert options["host"] == "127.0.0.1" and options["workers"] == 1
    assert not options["access_log"] and not options["proxy_headers"]


@pytest.mark.parametrize("url", [
    None, 23, True, [URL], {"url": URL}, "", "acme/widget#23",
    "file:///etc/passwd", "http://github.com/acme/widget/issues/23",
    "https://127.0.0.1/acme/widget/issues/23", "https://[::1]/acme/widget/issues/23",
    "https://169.254.169.254/latest/meta-data/",
    "https://api.github.com/repos/acme/widget/issues/23",
    "https://github.com.example.org/acme/widget/issues/23",
    "https://github.com@evil.invalid/acme/widget/issues/23",
    "https://alice:secret@github.com/acme/widget/issues/23",
    "https://github.com:443/acme/widget/issues/23",
    "https://github.com\\@evil.invalid/acme/widget/issues/23",
    "https://github.com./acme/widget/issues/23", "https://gıthub.com/acme/widget/issues/23",
    "https://github.com/acme/../issues/23", "https://github.com/acme/./issues/23",
    "https://github.com/acme/%2e%2e/issues/23", "https://github.com/acme%2fwidget/issues/23",
    "https://github.com/acme/widget/pull/23", "https://github.com/acme/widget/discussions/23",
    "https://github.com/acme/widget/issues/0", "https://github.com/acme/widget/issues/01",
    "https://github.com/acme/widget/issues/2147483648", "https://github.com/acme/widget/issues/１",
    "https://github.com/" + "a" * 40 + "/widget/issues/23",
    "https://github.com/acme/" + "b" * 101 + "/issues/23",
    URL + "#issuecomment-23", URL + "?token=secret", URL + "/", URL + "/comments",
    URL + "%00", URL + "\x00", " " + URL, URL + " ", URL + "\r\nX-Other: secret",
])
async def test_strict_issue_urls_rejected_before_io(client, github, url):
    response = await investigate(client, url)
    assert response.status_code == 422
    failure = Failure.model_validate_json(response.content)
    assert failure.error.code == "invalid_request" and failure.result is None
    assert "secret" not in response.text and URL not in response.text
    assert not github.calls


@pytest.mark.parametrize("body,content_type,status", [
    (b"", "application/json", 400),
    (b'{"url":', "application/json", 400),
    (b'{"url":NaN}', "application/json", 400),
    (b'\xff', "application/json", 400),
    (b'["secret"]', "application/json", 422),
    (b"{}", "application/json", 422),
    (json.dumps({"url": URL, "token": "secret"}).encode(), "application/json", 422),
    (f'{{"url":"secret","url":"{URL}"}}'.encode(), "application/json", 400),
    (b"x" * 1025, "application/json", 413),
    (b"{}", "text/plain", 415),
    (b"{}", "application/x-www-form-urlencoded", 415),
    (b"{}", "application/json; charset=utf-16", 415),
    (b"{}", None, 415),
])
async def test_invalid_request_bodies_are_never_echoed(client, github, body, content_type, status):
    headers = {"Content-Type": content_type} if content_type else {}
    response = await client.post(ENDPOINT, content=body, headers=headers)
    assert response.status_code == status and response.json()["result"] is None
    assert "secret" not in response.text and not github.calls


async def test_request_smuggling_and_extra_options_rejected(client, github):
    length = str(len(httpx.Request("POST", "http://test", json={"url": URL}).content))
    for headers in (
        [("content-type", "application/json"), ("content-type", "text/plain")],
        [("content-encoding", "gzip")],
        [("content-length", "2")],
        [("content-length", "bad")],
        [("content-length", "17"), ("content-length", "20")],
        [("content-length", length), ("transfer-encoding", "chunked")],
    ):
        response = await client.post(ENDPOINT, json={"url": URL}, headers=headers)
        assert response.status_code in (400, 415)
    response = await client.post(ENDPOINT + "?token=secret", json={"url": URL})
    assert response.status_code == 422 and "secret" not in response.text
    assert not github.calls


async def test_body_limit_counts_streamed_bytes_and_request_timeout(client, github, monkeypatch):
    headers = {"Content-Type": "application/json; charset=UTF-8"}

    async def stream():
        yield b" " * 1024
        yield json.dumps({"url": URL}).encode()

    response = await client.post(ENDPOINT, content=stream(), headers=headers)
    assert response.status_code == 413

    async def slow():
        yield b"{"
        await asyncio.Event().wait()

    monkeypatch.setattr("api.app.BODY_TIMEOUT", 0.01)
    response = await client.post(ENDPOINT, content=slow(), headers=headers)
    assert response.status_code == 408 and response.json()["error"]["code"] == "request_timeout"
    assert not github.calls


async def test_unknown_routes_methods_and_cors_do_not_redirect(client, github):
    response = await client.get(ENDPOINT)
    assert response.status_code == 405 and response.headers["allow"] == "POST"
    assert response.json()["error"]["code"] == "method_not_allowed"
    for path in (ENDPOINT + "/", "/secret", "/docs", "/redoc"):
        response = await client.post(path, json={"url": URL}, headers={"host": "evil.invalid"})
        assert response.status_code == 404 and "location" not in response.headers
        assert "secret" not in response.text
    response = await client.options(ENDPOINT, headers={"Origin": "https://evil.invalid"})
    assert "access-control-allow-origin" not in response.headers and not github.calls


async def test_credentials_are_server_only_and_timeline_is_anonymous(client, github, caplog):
    caplog.set_level(logging.DEBUG)
    github.routes[REPO] = httpx.Response(200, json=github.routes[REPO],
                                         headers={"set-cookie": "server-private=value; Path=/"})
    github.routes[ROOT]["body"] = f"server-private: {TOKEN}"
    response = await client.post(ENDPOINT, json={"url": URL}, headers={
        "Authorization": "Bearer browser-secret", "Cookie": "user=browser-secret",
        "Proxy-Authorization": "Basic browser-secret", "Origin": "https://evil.invalid",
    })
    assert response.status_code == 200 and response.json()["result"]["status"] == "green"
    assert "access-control-allow-origin" not in response.headers and "set-cookie" not in response.headers
    assert ROOT + "/timeline" in github.calls
    for value in (TOKEN, "server-private", "browser-secret"):
        assert value not in response.text and value not in caplog.text


@pytest.mark.parametrize("login", [
    TOKEN, "ghp_" + "A" * 36, "Bearer ghp_untrusted https://github.com/hidden/private/pull/1", "x" * 200,
])
async def test_credentials_in_assignment_reasons_never_returned_or_cached(client, github, caplog, login):
    github.routes[ROOT]["assignees"] = [{"login": login}]
    response = await investigate(client)
    assert login not in response.text and login not in caplog.text
    assert "ghp_untrusted" not in response.text and "hidden/private" not in response.text
    result = response.json()["result"]
    assert result is None or (result["status"] == "gray" and result["cache"]["expires_at"] is None)
    github.routes[ROOT]["assignees"] = []
    assert (await investigate(client)).json()["result"]["status"] == "green"
    assert github.calls.count(ROOT) == 2


async def test_credential_in_verified_source_link_cannot_escape(client, github):
    path = add_pr(github.routes, f"owner/{TOKEN}", body="Fixes acme/widget#23")
    github.routes[ROOT]["body"] = github.routes[path]["html_url"]
    response = await investigate(client)
    assert TOKEN not in response.text
    assert response.json()["result"] is None or response.json()["result"]["status"] == "gray"


async def test_public_repo_with_credential_prefix_and_bot_assignment_is_valid(client, github):
    url = github.add_issue(24, "acme/ghp_import")
    github.routes["/repos/acme/ghp_import/issues/24"]["assignees"] = [{"login": "helper[bot]"}]
    response = await investigate(client, url)
    assert response.status_code == 200 and response.json()["result"]["status"] == "red"
    assert response.json()["result"]["evidence_urls"] == [url]


@pytest.mark.parametrize("location", [
    "https://external.invalid/private", "http://127.0.0.1:8000/private",
    "https://api.github.com/repos/another/repo", "//169.254.169.254/other",
])
async def test_never_follow_redirects_or_return_location(client, github, location):
    github.routes[ROOT] = httpx.Response(302, headers={"Location": location})
    response = await investigate(client)
    assert response.status_code == 502 and "location" not in response.headers
    assert location not in response.text and github.calls == [REPO, ROOT]


async def test_untrusted_pagination_and_timeline_urls_cannot_change_destination(client, github):
    github.routes[ROOT + "/comments"] = httpx.Response(
        200, json=[], headers={"Link": '<https://api.github.com@evil.invalid/next?page=2>; rel="next"'},
    )
    github.routes[ROOT + "/timeline"] = [{"event": "cross-referenced", "source": {
        "issue": {"pull_request": {"url": "http://169.254.169.254/credentials"}},
    }}]
    response = await investigate(client)
    assert response.json()["result"]["status"] == "gray"
    assert github.calls == [REPO, ROOT, ROOT + "/comments", ROOT + "/timeline", "IssueLinks:23"]


@pytest.mark.parametrize("source", ["timeline", "graphql", "body", "review"])
async def test_private_references_never_exposed_or_logged(client, github, caplog, source):
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="httpx")
    secret = "private-owner/hidden-repo"
    if source == "timeline":
        github.routes[ROOT + "/timeline"] = [{"event": "cross-referenced", "source": {"issue": {
            "repository": {"private": True, "full_name": secret},
            "pull_request": {"url": f"https://api.github.com/repos/{secret}/pulls/9"},
        }}}]
    elif source == "graphql":
        links = github.routes["IssueLinks:23"]["data"]["repository"]["issue"]["closedByPullRequestsReferences"]
        links.update(nodes=[{"number": 9, "repository": {"visibility": "PRIVATE", "nameWithOwner": secret}}],
                     totalCount=1)
    elif source == "body":
        github.routes[ROOT]["body"] = f"https://github.com/{secret}/pull/9"
        github.routes[f"/repos/{secret}"] = {"private": True, "full_name": secret}
    else:
        path = add_pr(github.routes, secret, body="Fixes acme/widget#23")
        github.routes[ROOT]["body"] = github.routes[path]["html_url"]
        github.routes[path + "/reviews"] = httpx.Response(404, text=f"{secret} {TOKEN}")
    response = await investigate(client)
    result = response.json()["result"]
    assert result["status"] == "gray" and result["retrieval_status"] == "partial"
    assert result["evidence_urls"] == [URL] and result["cache"]["expires_at"] is None
    assert secret not in response.text and secret not in caplog.text
    if source in ("timeline", "graphql"):
        assert all(secret not in call for call in github.calls)
    if source == "body":
        assert f"/repos/{secret}/pulls/9" not in github.calls


@pytest.mark.parametrize("source", ["timeline", "restricted_issue", "restricted_pr", "graphql"])
async def test_restricted_reference_cannot_be_reopened_by_issue_text(client, github, source):
    secret = "private-owner/hidden-repo"
    path = add_pr(github.routes, secret, body="Fixes acme/widget#23")
    github.routes[ROOT]["body"] = github.routes[path]["html_url"]
    if source == "graphql":
        links = github.routes["IssueLinks:23"]["data"]["repository"]["issue"]["closedByPullRequestsReferences"]
        links.update(nodes=[{"number": 5, "repository": {"visibility": "PRIVATE", "nameWithOwner": secret}}],
                     totalCount=1)
    else:
        issue = {"pull_request": {"url": f"https://api.github.com{path}"}}
        if source == "timeline":
            issue["repository"] = {"private": True, "full_name": secret}
        elif source == "restricted_pr":
            issue["repository"] = {"private": True}
        else:
            issue = {"visibility": "internal", "number": 7,
                     "html_url": f"https://github.com/{secret}/issues/7#issuecomment-23"}
        github.routes[ROOT + "/timeline"] = [{"event": "cross-referenced", "source": {"issue": issue}}]
    response = await investigate(client)
    assert response.json()["result"]["status"] == "gray" and secret not in response.text
    assert not any(secret in key for key in github.calls)


async def test_restricted_page_stops_pagination_before_next_request(client, github):
    path = ROOT + "/timeline"
    github.routes[path] = httpx.Response(
        200, json=[{"event": "labeled", "repository": {"private": True}}],
        headers={"Link": f'<https://api.github.com{path}?page=2>; rel="next"'},
    )
    response = await investigate(client)
    assert response.status_code == 404 and response.json()["error"]["code"] == "issue_unavailable"
    assert github.calls == [REPO, ROOT, ROOT + "/comments", path]


async def test_unexpected_worker_error_is_safe_and_frees_capacity(client, github, caplog):
    original = github.routes[ROOT]
    github.routes[ROOT] = RuntimeError(f"private-detail {TOKEN}")
    response = await investigate(client)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error" and response.json()["result"] is None
    for value in ("private-detail", TOKEN, "Traceback"):
        assert value not in caplog.text and value not in response.text
    github.routes[ROOT] = original
    assert (await investigate(client)).status_code == 200
