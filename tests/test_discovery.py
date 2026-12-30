from unittest.mock import Mock

import httpx
import pytest

from backend.discovery import search_issues, search_repositories
from backend.github_client import GitHubClient
from backend.inputs import parse_issue, parse_repository


@pytest.mark.parametrize("value", [
    " A-team/app_v1.2 ", "HTTPS://GITHUB.COM/A-team/app_v1.2/",
    "https://github.com/A-team/app_v1.2.git",
    "https://github.com/A-team/app_v1.2?tab=readme-ov-file#usage",
])
def test_normalize_repository(value):
    assert parse_repository(value) == ("A-team", "app_v1.2")
    assert parse_issue(value, "23") == ("A-team", "app_v1.2", 23)


def test_issue_comment_url():
    url = "https://github.com/org/.github/issues/137?view=1#issuecomment-210"
    assert parse_issue(url) == ("org", ".github", 137)
    with pytest.raises(ValueError):
        parse_issue(url, 312)


@pytest.mark.parametrize("reference", [
    "", "a", "a/..", "a/.", "a/%2e", "a/b/../d", "a/b?ref=1", "a/b#9",
    "a/b\\c", "//github.com/a/b", "http://github.com/a/b",
    "https://github.com.evil.org/a/b", "https://github.com@evil.org/a/b",
    "https://user@github.com/a/b", "https://github.com:8080/a/b",
    "https://github.com/a/b/pull/1", "https://github.com/a/b/issues/0",
    "https://github.com/a/b/issues/3/extra", "https://github.com/a/../issues/3",
    "https://github.com/\ta/b", None,
])
def test_invalid_references(reference):
    with pytest.raises(ValueError):
        parse_repository(reference)
    with pytest.raises(ValueError):
        parse_issue(reference)


@pytest.mark.parametrize("number", [True, None, -1, 0, "4.2", " 1", "1/comments", "٠١"])
def test_invalid_issue_number(number):
    with pytest.raises(ValueError):
        parse_issue("acme/api", number)


def test_repository_search_only_public():
    client = Mock()
    client.search.return_value = {
        "total_count": 4, "incomplete_results": True,
        "items": [
            {"private": False, "full_name": "acme/db", "language": "C++"},
            {"private": True}, {"private": False, "visibility": "internal"}, {},
        ],
    }
    result = search_repositories(client, "database", "C++", 5)
    client.search.assert_called_once_with(
        "/search/repositories", '"database" is:public language:"C++"', 5
    )
    assert result["incomplete_results"] is True
    assert [item["full_name"] for item in result["items"]] == ["acme/db"]


def test_issue_filters_and_defensive_scope():
    client = Mock()
    issue = {
        "number": 94, "title": "Test timeout", "labels": [{"name": "bug"}],
        "state": "closed", "repository_url": "https://api.github.com/repos/A/B",
    }
    client.search.return_value = {
        "total_count": 3, "incomplete_results": False,
        "items": [
            issue, {"pull_request": {}},
            {**issue, "repository_url": "https://api.github.com/repos/a/other"},
        ],
    }
    result = search_issues(client, "https://github.com/a/b", "timeout", "closed",
                           ["bug", "good first issue"], 9)
    client.require_public.assert_called_once_with("a", "b")
    client.search.assert_called_once_with(
        "/search/issues", '"timeout" repo:a/b is:public is:issue state:closed '
        'label:"bug" label:"good first issue"', 9,
    )
    assert result["items"] == [{
        "number": 94, "title": "Test timeout", "state": "closed",
        "labels": ["bug"], "html_url": "https://github.com/a/b/issues/94",
    }]


def test_issue_listing():
    client = Mock()
    client.search.return_value = {"items": [], "total_count": 0, "incomplete_results": False}
    search_issues(client, "acme/site")
    assert "state:open" in client.search.call_args.args[1]
    search_issues(client, "acme/site", state="all")
    assert "state:" not in client.search.call_args.args[1]
    client.require_public.side_effect = ValueError("non-public repository")
    with pytest.raises(ValueError):
        search_issues(client, "acme/private")
    assert client.search.call_count == 2


def test_malformed_search_siblings_are_explicitly_incomplete():
    client = Mock()
    client.search.return_value = {
        "items": [None, {"full_name": "a/b", "private": False}, {}],
        "total_count": 3, "incomplete_results": False,
    }
    repos = search_repositories(client, "web")
    assert repos["incomplete_results"] and [r["full_name"] for r in repos["items"]] == ["a/b"]
    client.search.return_value["items"] = [
        {}, {"number": 2, "title": "test", "labels": [], "state": "open",
              "repository_url": "https://api.github.com/repos/a/b"}, None,
        {"number": 3, "title": "restricted", "labels": [], "state": "open", "private": True,
         "repository_url": "https://api.github.com/repos/a/b"},
        {"number": 4, "title": "restricted", "labels": [], "state": "open",
         "repository": {"visibility": "internal"}, "repository_url": "https://api.github.com/repos/a/b"},
    ]
    issues = search_issues(client, "a/b")
    assert issues["incomplete_results"] and [i["number"] for i in issues["items"]] == [2]


@pytest.mark.parametrize("options", [
    {"state": "bad"}, {"keyword": '" OR is:private'}, {"labels": [""]},
    {"labels": ['bug" repo:secret/private']}, {"limit": 0}, {"limit": 1001},
])
def test_invalid_filters_before_network(options):
    client = Mock()
    with pytest.raises(ValueError):
        search_issues(client, "foo/bar", **options)
    assert not client.mock_calls


@pytest.mark.parametrize(("max_pages", "expected"), [(1, 100), (2, 101)])
def test_search_pagination(monkeypatch, max_pages, expected):
    monkeypatch.setattr("backend.github_client.load_dotenv", lambda: None)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    pages = []

    def handler(request):
        assert request.url.path == "/search/repositories"
        assert request.url.params["q"] == '"sql" is:public'
        assert request.url.params["per_page"] == "100"
        page = int(request.url.params.get("page", 1))
        pages.append(page)
        link = f'<https://api.github.com/search/repositories?page={page + 1}>; rel="next"'
        return httpx.Response(200, headers={"Link": link}, json={
            "total_count": 350, "incomplete_results": page == 2,
            "items": [{"full_name": f"org/db-{page}-{i}", "private": False}
                      for i in range(100)],
        })

    client = GitHubClient(transport=httpx.MockTransport(handler), max_pages=max_pages)
    try:
        result = search_repositories(client, "sql", limit=101)
    finally:
        client.close()
    assert pages == list(range(1, max_pages + 1))
    assert result["incomplete_results"] is True
    assert len(result["items"]) == expected
    assert result["total_count"] == 350

@pytest.mark.parametrize("url", [
    "https://gıthub.com/a/b/issues/4", "https://github.com/a/b/issues/4?bad\\path",
    "https://github.com/a/b/issues/4#%xx", "https://github.com/a/b/issues/4#bad#anchor",
])
def test_reject_malformed_issue_url(url):
    with pytest.raises(ValueError):
        parse_issue(url)
