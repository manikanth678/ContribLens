"""Offline transport regressions. The server, environment, and clock are synthetic."""

from unittest.mock import Mock

import httpx
import pytest

from backend.github_client import GitHubClient, GitHubRateLimitError, PartialPageError


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.setattr("backend.github_client.load_dotenv", lambda: None)
    monkeypatch.setenv("GITHUB_TOKEN", "offline-only")
    clock = Mock()
    clock.time.return_value = 1_700_000_000
    clock.monotonic.return_value = 20
    monkeypatch.setattr("backend.github_client.time", clock)
    handler = Mock()
    client = GitHubClient(transport=httpx.MockTransport(handler))
    try:
        yield client, handler, clock
    finally:
        client.close()


def page(rows, url):
    return httpx.Response(200, json=rows, headers={"Link": f'<{url}>; rel="next"'})


@pytest.mark.parametrize("url", [
    "https://api.github.com/items?page=1",
    "https://api.github.com/items?page=3",
    "https://api.github.com/items?page=2&page=1",
    "https://api.github.com/other?page=2",
    "https://api.github.com/items?per_page=1&page=2",
    "/items?page=2",
    "https://api.github.com@elsewhere.invalid/items?page=2",
])
def test_invalid_next_stops_before_second_request(transport, url):
    client, handler, _ = transport
    handler.side_effect = [page([1], url), httpx.Response(200, json=[])]
    with pytest.raises(PartialPageError) as exc:
        client.get_paginated("/items")
    assert exc.value.items == [1]
    assert handler.call_count == 1


def test_repeated_next_preserves_both_pages(transport):
    client, handler, _ = transport
    url = "https://api.github.com/items?page=2"
    handler.side_effect = [page([1], url), page([2], url)]
    with pytest.raises(PartialPageError) as exc:
        client.get_paginated("/items")
    assert exc.value.items == [1, 2]
    assert handler.call_count == 2


def test_numeric_repo_link_keeps_original_verified_path(transport):
    client, handler, _ = transport
    path = "/repos/owner/name/issues/5/comments"
    handler.side_effect = [
        httpx.Response(200, json={"id": 123, "private": False, "full_name": "owner/name"}),
        page([1], "https://api.github.com/repositories/123/issues/5/comments?page=2&per_page=100"),
        httpx.Response(200, json=[2]),
    ]
    assert client.get_paginated(path) == [1, 2]
    last = handler.call_args.args[0]
    assert last.url.path == path
    assert last.url.params["page"] == "2"


@pytest.mark.parametrize("status,body", [(401, b"{}"), (206, b"[]"), (200, b"{"), (204, b"")])
def test_unsuccessful_or_invalid_page_retains_earlier_items(transport, status, body):
    client, handler, _ = transport
    handler.side_effect = [
        page([1], "https://api.github.com/items?page=2"),
        httpx.Response(status, content=body),
    ]
    with pytest.raises(PartialPageError) as exc:
        client.get_paginated("/items")
    assert exc.value.items == [1]
    assert handler.call_count == 2


@pytest.mark.parametrize("failure", ["server", "json", "no-link", "rate-limit"])
def test_short_search_retains_earlier_items(transport, failure):
    client, handler, _ = transport
    data = {"total_count": 2, "incomplete_results": False, "items": [{"id": 1}]}
    first = page(data, "https://api.github.com/search/issues?page=2")
    responses = {
        "server": [first] + [httpx.Response(502) for _ in range(3)],
        "json": [first, httpx.Response(200, content=b"{")],
        "rate-limit": [first, httpx.Response(429, headers={"Retry-After": "90"})],
        "no-link": [httpx.Response(200, json=data)],
    }
    handler.side_effect = responses[failure]
    result = client.search("/search/issues", "is:issue is:public", limit=2)
    assert result["items"] == data["items"]
    assert result["incomplete_results"] is True


def test_search_failure_before_first_page_is_not_empty_success(transport):
    client, handler, _ = transport
    handler.return_value = httpx.Response(401)
    with pytest.raises(httpx.HTTPStatusError):
        client.search("/search/issues", "is:issue is:public", limit=10)
    assert handler.call_count == 1


@pytest.mark.parametrize("error", [httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError])
def test_transient_recovery_uses_bounded_backoff(transport, error):
    client, handler, clock = transport
    handler.side_effect = [error("offline"), httpx.Response(503), httpx.Response(200, json=[1])]
    assert client.get("/items") == [1]
    assert handler.call_count == 3
    delays = [call.args[0] for call in clock.sleep.call_args_list]
    assert len(delays) == 2 and 0 < delays[0] <= delays[1] <= 2


@pytest.mark.parametrize("status,headers", [
    (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000001"}),
    (429, {"Retry-After": "1"}),
    (503, {"Retry-After": "Tue, 14 Nov 2023 22:13:21 GMT"}),
])
def test_recovery_respects_short_delay(transport, status, headers):
    client, handler, clock = transport
    handler.side_effect = [httpx.Response(status, headers=headers), httpx.Response(200, json=[])]
    assert client.get("/items") == []
    assert handler.call_count == 2
    assert clock.sleep.call_count == 1 and clock.sleep.call_args.args[0] >= 1


@pytest.mark.parametrize("headers", [
    {},
    {"Retry-After": "bad"},
    {"Retry-After": "1", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000060"},
])
def test_secondary_cooldown_protects_other_calls_and_expires(transport, headers):
    client, handler, clock = transport
    handler.side_effect = [
        httpx.Response(403, headers=headers, json={"message": "You have exceeded a secondary rate limit."}),
        httpx.Response(200, json=[]),
    ]
    with pytest.raises(GitHubRateLimitError):
        client.get("/items")
    clock.monotonic.return_value += 30
    with pytest.raises(GitHubRateLimitError):
        client.get("/unrelated")
    assert handler.call_count == 1
    clock.sleep.assert_not_called()
    clock.monotonic.return_value += 31
    assert client.get("/items") == []


def test_malformed_header_does_not_shorten_cooldown(transport):
    client, handler, clock = transport
    handler.return_value = httpx.Response(429, headers={
        "Retry-After": "600", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "bad",
    })
    with pytest.raises(GitHubRateLimitError):
        client.get("/items")
    clock.monotonic.return_value += 120
    with pytest.raises(GitHubRateLimitError):
        client.get("/items")
    assert handler.call_count == 1


@pytest.mark.parametrize("link", [
    "not a valid Link", '<https://api.github.com/items?page=4>; rel="last"',
    '<https://api.github.com/items?page=2>; REL="next"',
    '<https://api.github.com/items?page=1>; rel="next"; rel="last"',
])
def test_ambiguous_pagination_is_never_complete(transport, link):
    client, handler, _ = transport
    handler.return_value = httpx.Response(200, json=[1], headers={"Link": link})
    with pytest.raises(PartialPageError):
        client.get_paginated("/items")


def test_public_timeline_uses_anonymous_view_with_authenticated_graphql(transport):
    client, handler, _ = transport
    path = "/repos/a/b/issues/9/timeline"
    link = f"https://api.github.com{path}?page=2"
    handler.side_effect = [
        httpx.Response(200, json={"full_name": "a/b", "private": False}),
        page([{"event": "commented"}], link),
        httpx.Response(200, json=[{"event": "cross-referenced"}]),
        httpx.Response(200, json={"data": {}}),
    ]
    assert len(client.get_paginated(path)) == 2
    client.graphql("query { viewer { login } }", {})
    requests = [call.args[0] for call in handler.call_args_list]
    assert ["authorization" in r.headers for r in requests] == [True, False, False, True]


def test_remembers_last_page_even_if_later_link_header_is_missing(transport):
    client, handler, _ = transport
    handler.side_effect = [
        httpx.Response(200, json=[1], headers={"Link": (
            '<https://api.github.com/items?page=2>; rel="next", '
            '<https://api.github.com/items?page=3>; rel="last"'
        )}),
        httpx.Response(200, json=[2]),
    ]
    with pytest.raises(PartialPageError) as exc:
        client.get_paginated("/items")
    assert exc.value.items == [1, 2]


@pytest.mark.parametrize("relation", ["next", "last"])
def test_duplicate_pagination_relations_cannot_conceal_a_page(transport, relation):
    client, handler, _ = transport
    link = ", ".join(f'<https://api.github.com/items?page={n}>; rel="{relation}"'
                     for n in (3, 2 if relation == "next" else 1))
    handler.side_effect = [httpx.Response(200, json=[1], headers={"Link": link}),
                           httpx.Response(200, json=[2])]
    with pytest.raises(PartialPageError) as exc:
        client.get_paginated("/items")
    assert exc.value.items == [1] and handler.call_count == 1


def test_full_page_without_metadata_needs_confirmation(transport):
    client, handler, _ = transport
    handler.side_effect = [httpx.Response(200, json=[1, 2]), httpx.Response(200, json=[3])]
    assert client.get_paginated("/items", {"per_page": 2}) == [1, 2, 3]
    assert handler.call_args.args[0].url.params["page"] == "2"


def test_oversized_page_cannot_confirm_completion(transport):
    client, handler, _ = transport
    handler.return_value = httpx.Response(200, json=[1, 2, 3])
    with pytest.raises(PartialPageError) as exc:
        client.get_paginated("/items", {"per_page": 2})
    assert exc.value.items == [1, 2, 3]


def test_full_page_with_only_a_previous_link_cannot_hide_the_next_page(transport):
    client, handler, _ = transport
    handler.side_effect = [
        page([1, 2], "https://api.github.com/items?page=2"),
        httpx.Response(200, json=[3, 4], headers={"Link": '<https://api.github.com/items?page=1>; rel="prev"'}),
        httpx.Response(200, json=[5]),
    ]
    assert client.get_paginated("/items", {"per_page": 2}) == [1, 2, 3, 4, 5]
    assert handler.call_args.args[0].url.params["page"] == "3"


def test_last_anonymous_request_does_not_block_authenticated_sources(transport):
    client, handler, _ = transport
    handler.side_effect = [
        httpx.Response(200, json=[], headers={"X-RateLimit-Remaining": "0"}),
        httpx.Response(200, json={"data": {}}),
        httpx.Response(200, json=[]),
    ]
    assert client.get("/example/timeline") == []
    assert client.graphql("query { viewer { login } }", {}) == {"data": {}}
    assert client.get("/items") == []
    with pytest.raises(GitHubRateLimitError):
        client.get("/other/timeline")
    assert handler.call_count == 3


def test_graphql_200_rate_limit_is_an_error_and_stops_queries(transport):
    client, handler, _ = transport
    handler.return_value = httpx.Response(200, json={
        "errors": [{"type": "RATE_LIMITED", "message": "sensitive"}], "data": None,
    })
    for _ in range(2):
        with pytest.raises(GitHubRateLimitError, match="^((?!sensitive).)*$"):
            client.graphql("query { viewer { login } }", {})
    assert handler.call_count == 1


def test_investigation_deadline_stops_retry_and_preserves_earlier_pages(transport):
    from backend.github_client import RequestBudgetError

    client, handler, clock = transport

    def respond(request):
        if request.url.params.get("page") == "2":
            clock.monotonic.return_value += 181
            raise httpx.ReadTimeout("timeout")
        return page([1], "https://api.github.com/items?page=2")

    handler.side_effect = respond
    with pytest.raises(PartialPageError) as exc:
        client.get_paginated("/items")
    assert exc.value.items == [1] and isinstance(exc.value.cause, RequestBudgetError)
    assert handler.call_count == 2


@pytest.mark.parametrize("graphql", [True, False])
def test_explicit_secondary_limit_overrides_exhausted_resource(transport, graphql):
    client, handler, clock = transport
    error = {"message": "You have exceeded a secondary rate limit."}
    handler.return_value = httpx.Response(
        200 if graphql else 403, json={"errors": [error]} if graphql else error,
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000001"},
    )
    with pytest.raises(GitHubRateLimitError):
        if graphql:
            client.graphql("query { viewer { login } }", {})
        else:
            client.get("/example/timeline")
    clock.monotonic.return_value += 30
    with pytest.raises(GitHubRateLimitError):
        if graphql:
            client.get("/example/timeline")
        else:
            client.graphql("query { viewer { login } }", {})
    assert handler.call_count == 1
    clock.sleep.assert_not_called()
