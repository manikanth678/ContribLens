"""Use the real ASGI app, collector and classifier with an in-memory GitHub."""

import json
from datetime import datetime, timedelta

import httpx
import pytest

from api.app import create_app
from tests.test_retriever import NOW, issue

TOKEN = "test-only-server-credential"
SLUG = "acme/widget"
URL = f"https://github.com/{SLUG}/issues/23"
REPO = f"/repos/{SLUG}"
ROOT = REPO + "/issues/23"
ENDPOINT = "/v1/investigate"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Clock:
    elapsed = 0

    def monotonic(self):
        return self.elapsed

    def time(self):
        return NOW.timestamp() + self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    clock = Clock()

    class DateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW + timedelta(seconds=clock.elapsed)

    for module in ("backend.evidence", "api.lookup", "api.service"):
        monkeypatch.setattr(module + ".datetime", DateTime)
    monkeypatch.setattr("backend.github_client.time", clock)
    monkeypatch.setattr("api.service.monotonic", clock.monotonic)
    monkeypatch.setattr("api.lookup.monotonic", clock.monotonic)
    return clock


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("API tests must not load local credentials or use the network")

    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    monkeypatch.setattr("backend.github_client.load_dotenv", forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


class GitHub:
    def __init__(self):
        self.calls = []
        self.routes = {REPO: {"full_name": SLUG, "private": False, "visibility": "public"}}
        self.add_issue(23)

    def add_issue(self, number, slug=SLUG):
        self.routes.setdefault(f"/repos/{slug}", {"full_name": slug, "private": False})
        path = f"/repos/{slug}/issues/{number}"
        self.routes[path] = issue(slug, number)
        self.routes[path + "/comments"] = []
        self.routes[path + "/timeline"] = []
        self.routes[f"IssueLinks:{number}"] = {"data": {"repository": {
            "visibility": "PUBLIC",
            "issue": {
                "url": self.routes[path]["html_url"],
                "closedByPullRequestsReferences": {
                    "nodes": [], "totalCount": 0, "pageInfo": {"hasNextPage": False},
                },
            },
        }}}
        return self.routes[path]["html_url"]

    def handle(self, request):
        assert request.url.scheme == "https" and request.url.netloc == b"api.github.com"
        assert "cookie" not in request.headers and "proxy-authorization" not in request.headers
        assert all(0 < t <= 5 for t in request.extensions["timeout"].values())
        key = request.url.path
        if key.endswith("/timeline"):
            assert "authorization" not in request.headers
        else:
            assert request.headers["authorization"] == f"Bearer {TOKEN}"
        if key == "/graphql":
            payload = json.loads(request.content)
            operation, name = payload["query"].split()[:2]
            assert request.method == "POST" and operation == "query"
            key = f"{name.split('(')[0]}:{payload['variables']['number']}"
        else:
            assert request.method == "GET"
        self.calls.append(key)
        if key not in self.routes:
            pytest.fail("Unexpected GitHub call: " + key)
        value = self.routes[key]
        if callable(value):
            value = value(request)
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, httpx.Response) else httpx.Response(200, json=value)

    def transport(self):
        return httpx.MockTransport(self.handle)


@pytest.fixture
def github():
    return GitHub()


@pytest.fixture
async def client(github):
    app = create_app(transport_factory=github.transport)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def investigate(client, url=URL):
    return await client.post(ENDPOINT, json={"url": url})
