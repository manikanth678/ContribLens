"""Exercise the manual check through mocked HTTP only, including the real collector."""

import json

import httpx
import pytest

from backend import retriever
from backend.github_client import GitHubClient
from scripts import smoke_neovim as smoke
from tests.test_retriever import issue

ROOT = "/repos/neovim/neovim/issues/43518"
PROBE = "NeovimDiscussionSmoke"


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_TOKEN", "mock-only")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("ISSUE_URL", "https://github.com/neovim/neovim/issues/43518")
    calls = []

    def discussion():
        return {"data": {"repository": {
            "visibility": "PUBLIC", "nameWithOwner": "neovim/neovim",
            "discussion": {"number": 43502, "url": "https://github.com/neovim/neovim/discussions/43502"},
        }}}

    routes = {
        PROBE: discussion(),
        "/repos/neovim/neovim": {"full_name": "neovim/neovim", "private": False},
        ROOT: dict(issue("neovim/neovim", 43518), body="sensitive-text #43502", assignees=[{"login": "dev"}]),
        ROOT + "/comments": [],
        ROOT + "/timeline": [],
        "IssueLinks": {"data": {"repository": {"visibility": "PUBLIC", "issue": {
            "url": "https://github.com/neovim/neovim/issues/43518",
            "closedByPullRequestsReferences": {"nodes": [], "totalCount": 0, "pageInfo": {"hasNextPage": False}},
        }}}},
        "/repos/neovim/neovim/issues/43502": httpx.Response(404),
        "DiscussionReference": discussion(),
    }

    def handle(request):
        assert request.url.host == "api.github.com"
        key = request.url.path
        auth = request.headers.get("authorization")
        assert auth == (None if key.endswith("/timeline") else "Bearer mock-only")
        if key == "/graphql":
            payload = json.loads(request.content)
            assert request.method == "POST" and payload["query"].strip().startswith("query ")
            key = payload["query"].split()[1].split("(")[0]
            assert payload["variables"]["number"] == (43518 if key == "IssueLinks" else 43502)
        else:
            assert request.method == "GET"
        calls.append(key)
        result = routes[key]
        return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

    def client():
        return GitHubClient(transport=httpx.MockTransport(handle))

    monkeypatch.setattr(smoke, "GitHubClient", client)
    monkeypatch.setattr(retriever, "GitHubClient", client)
    return routes, calls


def test_smoke_checks_both_graphql_paths_and_accepts_an_assigned_issue(hosted, capsys):
    _, calls = hosted
    assert smoke.main() == 0
    assert calls == [
        PROBE, "/repos/neovim/neovim", ROOT, ROOT + "/comments", ROOT + "/timeline",
        "IssueLinks", "/repos/neovim/neovim/issues/43502", "DiscussionReference",
    ]
    out, err = capsys.readouterr()
    assert not err and smoke.DISCUSSION_URL in out and smoke.ISSUE_URL in out
    assert "sensitive-text" not in out and "mock-only" not in out


@pytest.mark.parametrize("key,value", [
    ("GITHUB_ACTIONS", "false"), ("GITHUB_EVENT_NAME", "push"),
    ("ISSUE_URL", "https://github.com/other/repo/issues/43518"), ("GITHUB_TOKEN", " "),
])
def test_smoke_refuses_unintended_runs_before_any_request(hosted, monkeypatch, key, value):
    _, calls = hosted
    monkeypatch.setenv(key, value)
    assert smoke.main() == 1 and not calls


@pytest.mark.parametrize("problem", ["permission", "errors", "private", "repository", "number", "url", "absent"])
def test_failed_graphql_probe_stops_before_retrieval(hosted, capsys, problem):
    routes, calls = hosted
    repo = routes[PROBE]["data"]["repository"]
    if problem == "permission":
        routes[PROBE] = httpx.Response(403, text="sensitive-text")
    elif problem == "errors":
        routes[PROBE]["errors"] = [{"message": "sensitive-text"}]
    elif problem == "private":
        repo["visibility"] = "PRIVATE"
    elif problem == "repository":
        repo["nameWithOwner"] = "other/repo"
    elif problem == "number":
        repo["discussion"]["number"] = 43503
    elif problem == "url":
        repo["discussion"]["url"] = "https://github.com/other/repo/discussions/43502"
    else:
        repo["discussion"] = None
    assert smoke.main() == 1 and calls == [PROBE]
    out, err = capsys.readouterr()
    assert not out and err and "sensitive-text" not in err and "mock-only" not in err


@pytest.mark.parametrize("problem", ["timeline", "fallback", "reference", "metadata"])
def test_direct_probe_cannot_substitute_for_complete_evidence(hosted, capsys, problem):
    routes, calls = hosted
    if problem == "timeline":
        routes[ROOT + "/timeline"] = httpx.Response(429, text="sensitive-text")
    elif problem == "fallback":
        routes["DiscussionReference"]["errors"] = [{"message": "sensitive-text"}]
    elif problem == "reference":
        routes[ROOT]["body"] = "sensitive-text without a discussion reference"
    else:
        routes[ROOT]["author_association"] = "UNKNOWN_ROLE"
    assert smoke.main() == 1 and ROOT in calls
    out, err = capsys.readouterr()
    assert smoke.DISCUSSION_URL in out and "Complete retrieval" not in out and err
    assert "sensitive-text" not in out + err and "mock-only" not in out + err
