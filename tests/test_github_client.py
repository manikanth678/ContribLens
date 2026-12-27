import httpx
import pytest

from backend.github_client import (
    GitHubClient,
    GitHubRateLimitError
)


@pytest.fixture
def make_client(monkeypatch):
    monkeypatch.setattr("backend.github_client.load_dotenv", lambda: None)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    clients = []

    def create(handler):
        client = GitHubClient()
        client.close()

        client.client = httpx.Client(
            base_url="https://api.github.com",
            transport=httpx.MockTransport(handler)
        )

        clients.append(client)
        return client

    yield create

    for client in clients:
        client.close()


def test_successful_request(make_client):
    client = make_client(
        lambda request: httpx.Response(
            200, json={"name": "ContribLens"}
        )
    )

    assert client.get("/repos/test/ContribLens") == {
        "name": "ContribLens"
    }


def test_not_found(make_client):
    client = make_client(
        lambda request: httpx.Response(404)
    )

    with pytest.raises(httpx.HTTPStatusError):
        client.get("/missing")


def test_rate_limit_403(make_client):
    client = make_client(
        lambda request: httpx.Response(
            403,
            headers={"x-ratelimit-remaining": "0"}
        )
    )

    with pytest.raises(GitHubRateLimitError):
        client.get("/test")


def test_rate_limit_429(make_client):
    client = make_client(
        lambda request: httpx.Response(429)
    )

    with pytest.raises(GitHubRateLimitError):
        client.get("/test")


def test_pagination(make_client):
    def handler(request):

        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[{"id": 2}])

        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={
                "Link": '<https://api.github.com/test?page=2>; rel="next"'
            }
        )

    client = make_client(handler)

    assert client.get_paginated("/test") == [
        {"id": 1},
        {"id": 2}
    ]


def test_invalid_pagination_url(make_client):
    client = make_client(
        lambda request: httpx.Response(
            200,
            json=[],
            headers={
                "Link": '<https://example.com/test>; rel="next"'
            }
        )
    )

    with pytest.raises(ValueError):
        client.get_paginated("/test")