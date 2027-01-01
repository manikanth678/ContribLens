import json
from datetime import timedelta
from functools import partial
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from api.app import create_app
from api.models import Failure, Investigation, Success
from backend import retriever
from backend.github_client import GitHubClient
from cli import investigate as cli
from engine.classifier import classify_if_complete
from tests.api.conftest import ENDPOINT, REPO, ROOT, SLUG, TOKEN, URL, investigate
from tests.test_evidence_reliability import add_pr
from tests.test_retriever import NOW, comment

pytestmark = pytest.mark.anyio


async def test_probes_and_checked_in_contract_need_no_github(client, github):
    assert (await client.get("/health")).json() == {"status": "ok"}
    assert (await client.get("/ready")).json() == {"status": "ready"}
    response = await client.get("/openapi.json")
    spec = response.json()
    assert response.status_code == 200 and TOKEN not in response.text
    assert spec == json.loads((Path(__file__).parents[2] / "docs/openapi.json").read_text("utf-8"))
    assert set(spec["paths"]) == {"/health", "/ready", ENDPOINT}
    op = spec["paths"][ENDPOINT]["post"]
    request = op["requestBody"]["content"]["application/json"]["schema"]
    assert request["required"] == ["url"] and request["additionalProperties"] is False
    for code in ("200", "400", "404", "408", "413", "415", "422", "429", "500", "502", "503", "504"):
        schema = op["responses"][code]["content"]["application/json"]["schema"]
        assert schema["$ref"].endswith("/Success" if code == "200" else "/Failure")
    assert not github.calls


@pytest.mark.parametrize("token", ["", "   ", "broken\nheader", "not a token"])
async def test_not_ready_never_fetches_or_reads_dotenv(github, monkeypatch, token):
    monkeypatch.setenv("GITHUB_TOKEN", token)
    app = create_app(transport_factory=github.transport)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/health")).status_code == 200
        for response in (await client.get("/ready"), await investigate(client)):
            assert response.status_code == 503
            error = Failure.model_validate_json(response.content)
            assert error.error.code == "not_ready" and error.result is None
            assert response.headers["cache-control"] == "no-store"
    assert not github.calls


@pytest.mark.parametrize("state", ["green", "yellow", "red", "gray"])
async def test_decision_and_sources_match_existing_cli(client, github, state, monkeypatch, capsys):
    issue = github.routes[ROOT]
    if state == "yellow":
        issue["comments"] = 1
        github.routes[ROOT + "/comments"] = [dict(
            comment(SLUG, 23, 11, "I'd like to work on this."), author_association="NONE",
        )]
    elif state == "red":
        issue["assignees"] = [{"login": "helper"}]
    elif state == "gray":
        issue["created_at"] = issue["updated_at"] = (NOW - timedelta(days=91)).isoformat()

    response = await investigate(client)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    result = Success.model_validate_json(response.content).result
    assert result.status == state and result.retrieval_status == "complete"
    assert result.fetched_at == NOW and result.cache.expires_at == NOW + timedelta(seconds=60)
    assert not result.cache.hit and result.reasons and result.next_action
    assert URL in result.evidence_urls
    if state == "yellow":
        assert URL + "#issuecomment-11" in result.evidence_urls
    assert github.calls == [REPO, ROOT, ROOT + "/comments", ROOT + "/timeline", "IssueLinks:23"]
    assert "signals" not in response.text and "author" not in response.json()["result"]

    monkeypatch.setattr(retriever, "GitHubClient",
                        lambda: GitHubClient(token=TOKEN, transport=github.transport(), timeout=5))
    monkeypatch.setattr(cli, "classify_if_complete", partial(classify_if_complete, now=NOW))
    assert cli.main([URL, "--json"]) == 0
    cli_result = json.loads(capsys.readouterr().out)
    assert set(cli_result) == {"status", "reasons", "next_action", "evidence_urls", "signals"}
    for key in ("status", "reasons", "next_action", "evidence_urls"):
        assert response.json()["result"][key] == cli_result[key]


@pytest.mark.parametrize("linked_pr", [False, True])
async def test_verified_discussion_resolves_shorthand_and_preserves_linked_pr(client, github, linked_pr):
    github.routes[ROOT]["body"] = "See #42 for details."
    github.routes[REPO + "/issues/42"] = httpx.Response(404)
    discussion = f"https://github.com/{SLUG}/discussions/42"
    github.routes["DiscussionReference:42"] = {"data": {"repository": {
        "nameWithOwner": SLUG, "visibility": "PUBLIC", "discussion": {"number": 42, "url": discussion},
    }}}
    if linked_pr:
        add_pr(github.routes, SLUG)
        issue = github.routes["IssueLinks:23"]["data"]["repository"]["issue"]
        issue["closedByPullRequestsReferences"].update(
            nodes=[{"number": 5, "repository": {"nameWithOwner": SLUG, "visibility": "PUBLIC"}}],
            totalCount=1,
        )
    response = await investigate(client)
    result = Success.model_validate_json(response.content).result
    assert result.retrieval_status == "complete"
    assert github.calls.count("DiscussionReference:42") == 1
    assert REPO + "/pulls/42" not in github.calls
    if linked_pr:
        assert result.status == "red"
        assert result.evidence_urls == (URL, f"https://github.com/{SLUG}/pull/5", discussion)
        assert REPO + "/pulls/5/reviews" in github.calls
    else:
        assert result.status == "green" and result.evidence_urls == (URL, discussion)


async def test_verified_case_insensitive_source_host_serializes_as_canonical(client, github):
    github.routes[ROOT]["html_url"] = URL.replace("github.com", "GitHub.com")
    response = await investigate(client)
    assert response.status_code == 200
    assert Success.model_validate_json(response.content).result.evidence_urls == (URL,)


@pytest.mark.parametrize("cause", ["unresolved", "unverified", "missing_pr", "reviews", "comments", "malformed"])
async def test_incomplete_never_uses_surviving_signal_or_cache(client, github, cause):
    root = github.routes[ROOT]
    root["assignees"] = [{"login": "helper"}]
    if cause in ("unresolved", "unverified"):
        root["body"] = "Also see #42."
        github.routes[REPO + "/issues/42"] = httpx.Response(404)
        repo = {"nameWithOwner": SLUG, "visibility": "PUBLIC", "discussion": None}
        if cause == "unverified":
            repo["discussion"] = {"number": 42, "url": "https://github.com/other/repo/discussions/42"}
        github.routes["DiscussionReference:42"] = {"data": {"repository": repo}}
    elif cause in ("missing_pr", "reviews"):
        root["body"] = f"https://github.com/{SLUG}/pull/5"
        path = add_pr(github.routes, SLUG)
        github.routes[path if cause == "missing_pr" else path + "/reviews"] = httpx.Response(404)
    elif cause == "comments":
        root["comments"] = 1
    else:
        root["updated_at"] = "invalid"
    for _ in range(2):
        response = await investigate(client)
        assert response.status_code == 200
        result = Success.model_validate_json(response.content).result
        assert result.status == "gray" and result.retrieval_status == "partial"
        assert "partial" in result.reasons[0] and result.evidence_urls == (URL,)
        assert not result.cache.hit and result.cache.expires_at is None
        assert "helper" not in response.text
    assert github.calls.count(ROOT) == 2 and REPO + "/pulls/42" not in github.calls
    assert ("DiscussionReference:42" in github.calls) == (cause in ("unresolved", "unverified"))


@pytest.mark.parametrize("cause", ["private", "internal", "missing_repo", "missing_issue", "forbidden",
                                   "pr", "revoked"])
async def test_missing_and_restricted_roots_are_indistinguishable(client, github, cause):
    if cause in ("private", "internal"):
        github.routes[REPO].update(private=cause == "private", visibility=cause)
    elif cause == "revoked":
        github.routes["IssueLinks:23"]["data"]["repository"]["visibility"] = "PRIVATE"
    elif cause == "pr":
        github.routes[ROOT]["pull_request"] = {"url": "private-detail"}
    else:
        path = REPO if cause == "missing_repo" else ROOT
        github.routes[path] = httpx.Response(403 if cause == "forbidden" else 404, text="private-detail")
    response = await investigate(client)
    assert response.status_code == 404
    data = Failure.model_validate_json(response.content)
    assert data.error.code == "issue_unavailable" and data.result.retrieval_status == "failed"
    assert data.result.status == "gray" and data.result.reasons == (data.error.message,)
    assert data.result.evidence_urls == () and data.result.cache.expires_at is None
    assert not any(key in response.text.lower() for key in ("private", "internal", SLUG, "forbidden"))
    if cause in ("private", "internal", "missing_repo"):
        assert github.calls == [REPO]
    if cause in ("private", "internal"):
        github.routes[REPO].update(private=False, visibility="public")
    assert (await investigate(client)).json()["result"]["cache"]["hit"] is False
    assert github.calls.count(REPO) == 2


@pytest.mark.parametrize("problem", ["wrong_issue", "wrong_link", "wrong_type", "invalid_json", "unauthorized",
                                     "server_error", "disconnected"])
async def test_upstream_errors_are_structured(client, github, problem):
    if problem == "wrong_issue":
        github.routes[ROOT]["number"] = 25
    elif problem == "wrong_link":
        github.routes[ROOT]["html_url"] = "https://other.invalid/private-detail"
    else:
        github.routes[ROOT] = {
            "wrong_type": [],
            "invalid_json": httpx.Response(200, content=b"{"),
            "unauthorized": httpx.Response(401, text=TOKEN),
            "server_error": httpx.Response(503, text="private-detail"),
            "disconnected": httpx.ConnectError("private-detail"),
        }[problem]
    response = await investigate(client)
    assert response.status_code in (404, 502)
    assert (response.status_code == 404) == (problem in ("wrong_issue", "wrong_link"))
    failure = Failure.model_validate_json(response.content)
    assert failure.result.status == "gray" and failure.result.retrieval_status == "failed"
    assert failure.error.code in ("issue_unavailable", "upstream_error")
    assert TOKEN not in response.text and "private-detail" not in response.text


async def test_public_model_rejects_unsafe_incomplete_results(client):
    result = (await investigate(client)).json()["result"]
    for state in ("partial", "failed"):
        with pytest.raises(ValidationError):
            Investigation.model_validate(dict(result, retrieval_status=state))
        with pytest.raises(ValidationError):
            Investigation.model_validate(dict(result, retrieval_status=state, status="gray"))


@pytest.mark.parametrize("problem", ["missing_scope", "missing_source", "error_list", "invalid_role"])
async def test_inconsistent_complete_capture_cannot_be_green_or_cached(client, monkeypatch, problem):
    def broken(*args, **kwargs):
        evidence = retriever.retrieve_evidence(*args, **kwargs)
        assert evidence["retrieval_status"] == "complete"
        if problem == "missing_scope":
            del evidence["pr_discovery_scope"]
            del evidence["issue"]["closed_at"]  # otherwise valid legacy compact export
        elif problem == "missing_source":
            evidence["pr_discovery_scope"].pop()
        elif problem == "error_list":
            evidence["errors"].append({"source": "timeline", "error": "InvalidRecord"})
        else:
            evidence["issue"]["author_association"] = "UNKNOWN"
        return evidence

    monkeypatch.setattr("api.lookup.retrieve_evidence", broken)
    response = await investigate(client)
    result = Success.model_validate_json(response.content).result
    assert result.status == "gray" and result.retrieval_status == "partial"
    assert result.cache.expires_at is None
