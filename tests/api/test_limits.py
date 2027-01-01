import asyncio
import json
import threading
from datetime import timedelta

import httpx
import pytest

from api.app import create_app
from api.lookup import BoundedTransport
from api.models import Failure, IssueRequest, Success
from api.service import InvestigationService
from tests.api.conftest import ENDPOINT, REPO, ROOT, SLUG, TOKEN, URL, investigate
from tests.test_evidence_reliability import add_pr
from tests.test_retriever import NOW

pytestmark = pytest.mark.anyio


async def test_cache_is_case_insensitive_and_never_refreshes_capture_clock(client, github, clock):
    first = Success.model_validate_json((await investigate(client)).content).result
    assert first.fetched_at == NOW and not first.cache.hit
    assert first.cache.expires_at == NOW + timedelta(seconds=60)
    clock.sleep(59)
    hit = Success.model_validate_json((await investigate(client, URL.replace("acme", "Acme"))).content).result
    assert hit.cache.hit and hit.fetched_at == first.fetched_at
    assert hit.cache.expires_at == first.cache.expires_at and github.calls.count(ROOT) == 1
    clock.sleep(1)
    github.routes[ROOT]["assignees"] = [{"login": "helper"}]
    current = Success.model_validate_json((await investigate(client)).content).result
    assert not current.cache.hit and current.status == "red" and github.calls.count(ROOT) == 2
    assert current.fetched_at == NOW + timedelta(seconds=60)


async def test_no_stale_fallback_on_visibility_change(client, github, clock):
    assert (await investigate(client)).json()["result"]["status"] == "green"
    clock.sleep(61)
    github.routes[REPO]["private"] = True
    for _ in range(2):
        response = await investigate(client)
        assert response.status_code == 404
        assert response.json()["result"]["status"] == "gray"
    assert github.calls.count(REPO) == 3 and github.calls.count(ROOT) == 1


async def test_unavailable_sibling_invalidates_repository_cache(client, github):
    assert (await investigate(client)).status_code == 200
    sibling = github.add_issue(24)
    github.routes[REPO]["private"] = True
    assert (await investigate(client, sibling)).status_code == 404
    assert (await investigate(client)).status_code == 404
    assert github.calls.count(REPO) == 3 and github.calls.count(ROOT) == 1


@pytest.mark.parametrize("status", [403, 404, 410])
async def test_unreadable_visibility_failure_still_revokes_cached_results(client, github, status):
    assert (await investigate(client)).json()["result"]["status"] == "green"
    github.routes[REPO] = httpx.Response(
        status, stream=httpx.ByteStream(b"bad"), headers={"Content-Encoding": "gzip"},
    )
    for url in (github.add_issue(24), URL):
        response = await investigate(client, url)
        assert response.status_code == 404 and response.json()["error"]["code"] == "issue_unavailable"
        assert response.json()["result"]["evidence_urls"] == []
    assert github.calls.count(REPO) == 3 and github.calls.count(ROOT) == 1


@pytest.mark.parametrize("status", [404, 410])
async def test_missing_repository_invalidates_without_waiting_for_diagnostics(client, github, status):
    events = []

    class Diagnostic(httpx.SyncByteStream):
        def __iter__(self):
            events.append("read")
            yield b"private diagnostic"

        def close(self):
            events.append("closed")

    assert (await investigate(client)).status_code == 200
    github.routes[REPO] = lambda request: httpx.Response(status, stream=Diagnostic())
    assert (await investigate(client, github.add_issue(24))).status_code == 404
    assert (await investigate(client)).status_code == 404
    assert events == ["closed", "closed"]


async def test_confirmed_revocation_takes_precedence_over_earlier_timeout(client, github):
    assert (await investigate(client)).status_code == 200
    sibling = github.add_issue(24)
    github.routes[REPO + "/issues/24/timeline"] = httpx.Response(408)
    github.routes["IssueLinks:24"]["data"]["repository"]["visibility"] = "PRIVATE"
    revoked = await investigate(client, sibling)
    assert revoked.status_code == 404 and revoked.json()["error"]["code"] == "issue_unavailable"
    github.routes[REPO]["private"] = True
    assert (await investigate(client)).status_code == 404


@pytest.mark.parametrize("cross_repo", [False, True])
async def test_inflight_result_cannot_restore_revoked_visibility(client, github, cross_repo):
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()
    sibling = github.add_issue(24)
    if cross_repo:
        repo = "/repos/other/library"
        path = add_pr(github.routes, "other/library", body="Fixes acme/widget#23")
        github.routes[ROOT]["body"] = github.routes[path]["html_url"]
        sibling = "https://github.com/other/library/issues/24"
        last_call = path + "/reviews"
    else:
        repo, last_call = REPO, "IssueLinks:23"
    original = github.routes[last_call]

    def pause(request):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return original

    github.routes[last_call] = pause
    pending = asyncio.create_task(investigate(client))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        github.routes[repo]["private"] = True
        assert (await investigate(client, sibling)).status_code == 404
    finally:
        release.set()
        late = await pending
    assert late.status_code != 200 and "other/library" not in late.text
    assert late.json()["result"] is None or late.json()["result"]["status"] == "gray"
    current = await investigate(client)
    assert current.json()["result"]["status"] == "gray"
    assert github.calls.count(REPO) >= 2


@pytest.mark.parametrize("source", [
    "missing", "private", "linked", "timeline", "timeline_issue", "discussion", "pr", "base", "review",
    "restricted_pr", "restricted_review",
])
async def test_unavailable_cross_reference_invalidates_only_its_repository(client, github, source):
    assert (await investigate(client)).status_code == 200
    url = github.add_issue(24, "other/library")
    assert (await investigate(client, url)).status_code == 200
    sibling = github.add_issue(25, "other/library")
    root = github.routes["/repos/other/library/issues/25"]
    restricted = {"full_name": SLUG, "private": True}
    if source == "linked":
        links = github.routes["IssueLinks:25"]["data"]["repository"]["issue"]["closedByPullRequestsReferences"]
        links.update(nodes=[{"number": 5, "repository": {"nameWithOwner": SLUG, "visibility": "PRIVATE"}}],
                     totalCount=1)
    elif source == "timeline":
        github.routes["/repos/other/library/issues/25/timeline"] = [{"event": "cross-referenced", "source": {
            "issue": {"repository": restricted, "pull_request": {"url": f"https://api.github.com{REPO}/pulls/5"}},
        }}]
    elif source == "timeline_issue":
        github.routes["/repos/other/library/issues/25/timeline"] = [{"event": "cross-referenced", "source": {
            "issue": {"visibility": "internal", "number": 7, "html_url": f"https://GitHub.com/{SLUG}/issues/7"},
        }}]
    elif source in ("pr", "base", "review", "restricted_pr", "restricted_review"):
        path = add_pr(github.routes, SLUG)
        root["body"] = github.routes[path]["html_url"]
        if source == "restricted_pr":
            github.routes[path]["private"] = True
        elif source == "restricted_review":
            github.routes[path + "/reviews"] = [{"visibility": "internal", "state": "COMMENTED"}]
        elif source == "pr":
            github.routes[path]["repository"] = restricted
        elif source == "base":
            github.routes[path]["base"]["repo"] = restricted
        else:
            github.routes[path + "/reviews"] = [{"repository": restricted, "state": "COMMENTED"}]
    else:
        root["body"] = f"{SLUG}#5"
        if source == "discussion":
            github.routes[REPO + "/issues/5"] = httpx.Response(404)
            github.routes["DiscussionReference:5"] = {"data": {"repository": {
                "nameWithOwner": SLUG, "visibility": "INTERNAL", "discussion": None,
            }}}
        else:
            github.routes[REPO] = restricted if source == "private" else httpx.Response(404)
    partial = await investigate(client, sibling)
    assert partial.json()["result"]["status"] == "gray" and SLUG not in partial.text
    assert (await investigate(client, url)).json()["result"]["cache"]["hit"]
    github.routes[REPO] = restricted
    assert (await investigate(client)).status_code == 404


@pytest.mark.parametrize("size", [16384, 16385])
async def test_cache_size_includes_expiry_metadata(client, github, size):
    service = InvestigationService(TOKEN, github.transport)
    report = Success.model_validate_json((await investigate(client)).content).result
    empty = report.model_copy(update={"reasons": ("",)})
    text = "x" * (size - len(empty.model_dump_json().encode()))
    uncached = report.model_copy(update={
        "reasons": (text,), "cache": report.cache.model_copy(update={"expires_at": None}),
    })
    response = service._remember(URL, Success(result=uncached))
    assert (response.result.cache.expires_at is not None) == (size <= 16384)
    assert (URL in service._cache) == (size <= 16384)


async def test_cache_bounds_lru_and_excludes_cross_repository_reports(client, github, monkeypatch):
    monkeypatch.setattr("api.service.MAX_ENTRIES", 2)
    second = github.add_issue(24)
    third = github.add_issue(25)
    for url, hit in [(URL, False), (second, False), (URL, True), (third, False), (second, False)]:
        assert (await investigate(client, url)).json()["result"]["cache"]["hit"] is hit
    path = add_pr(github.routes, "other/library", body="Fixes acme/widget#23")
    github.routes[ROOT]["body"] = github.routes[path]["html_url"]
    for _ in range(2):
        result = (await investigate(client)).json()["result"]
        assert result["status"] == "red" and result["retrieval_status"] == "complete"
        assert github.routes[path]["html_url"] in result["evidence_urls"]
        assert result["cache"] == {"hit": False, "expires_at": None}
    assert github.calls.count(path) == 2


async def test_process_admission_window_does_not_charge_hits(client, github, clock, monkeypatch):
    monkeypatch.setattr("api.service.MAX_PER_MINUTE", 2)
    second = github.add_issue(24)
    third = github.add_issue(25)
    assert (await investigate(client)).status_code == 200
    clock.sleep(11)
    assert (await investigate(client, second)).status_code == 200
    response = await investigate(client, third)
    assert response.status_code == 429 and response.headers["retry-after"] == "49"
    error = Failure.model_validate_json(response.content)
    assert error.error.code == "rate_limited" and error.result is None
    assert error.error.retry_after_seconds == 49
    assert (await investigate(client)).json()["result"]["cache"]["hit"] is True
    assert github.calls.count(REPO) == 2
    clock.sleep(49)
    assert (await investigate(client, third)).status_code == 200


@pytest.mark.parametrize("path,status,delay", [
    (REPO, 429, 75), (ROOT, 403, 125), (ROOT + "/timeline", 429, 23), ("IssueLinks:23", 200, 60),
])
async def test_shared_github_cooldown_survives_client_close(client, github, clock, path, status, delay):
    if status == 200:
        github.routes[path] = {"errors": [{"type": "RATE_LIMITED", "message": "private-details"}]}
    else:
        github.routes[path] = httpx.Response(status, headers={"Retry-After": str(delay)}, text="private-details")
    response = await investigate(client)
    body = Failure.model_validate_json(response.content)
    assert response.status_code == 429 and response.headers["retry-after"] == str(delay)
    assert body.error.code == "github_rate_limited" and body.error.retry_after_seconds == delay
    assert body.result.status == "gray" and body.result.cache.expires_at is None
    assert body.result.retrieval_status == ("failed" if path in (REPO, ROOT) else "partial")
    assert "private-details" not in response.text
    calls = list(github.calls)
    second = github.add_issue(24)
    clock.sleep(delay - 1)
    paused = await investigate(client, second)
    assert paused.status_code == 429 and paused.headers["retry-after"] == "1"
    assert paused.json()["result"] is None and github.calls == calls
    assert (await client.get("/ready")).status_code == 200
    clock.sleep(1)
    github.routes[REPO] = {"full_name": "acme/widget", "private": False}
    assert (await investigate(client, second)).status_code == 200


async def test_exhausted_last_success_preserves_result_and_stops_new_calls(client, github, clock):
    github.routes[ROOT + "/timeline"] = httpx.Response(200, json=[], headers={
        "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(clock.time()) + 90),
    })
    assert (await investigate(client)).json()["result"]["status"] == "green"
    second = github.add_issue(24)
    assert (await investigate(client, second)).headers["retry-after"] == "90"
    assert (await investigate(client)).json()["result"]["cache"]["hit"] is True
    clock.sleep(61)
    assert (await investigate(client)).status_code == 429
    assert github.calls.count(REPO) == 1


async def test_exhausted_quota_blocks_admission_before_worker_finishes(client, github, clock):
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()
    last = github.routes["IssueLinks:23"]

    def pause(request):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return last

    github.routes["IssueLinks:23"] = pause
    github.routes[ROOT + "/timeline"] = httpx.Response(200, json=[], headers={
        "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(clock.time()) + 90),
    })
    pending = asyncio.create_task(investigate(client))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        paused = await investigate(client, github.add_issue(24))
        assert paused.status_code == 429 and paused.headers["retry-after"] == "90"
        assert github.calls.count(REPO) == 1
    finally:
        release.set()
        result = await pending
    assert result.status_code == 200


@pytest.mark.parametrize("status,headers,delay", [
    (429, {"Retry-After": "90"}, 90), (403, {"Retry-After": "90"}, 90),
    (200, {"X-RateLimit-Remaining": "0"}, 60),
])
async def test_cooldown_includes_time_reading_body(client, github, clock, status, headers, delay):
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()

    class SlowBody(httpx.SyncByteStream):
        def __iter__(self):
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(5)
            clock.sleep(4)
            yield b"[]"

    github.routes[ROOT + "/timeline"] = httpx.Response(status, stream=SlowBody(), headers=headers)
    pending = asyncio.create_task(investigate(client))
    sibling = github.add_issue(24)
    try:
        await asyncio.wait_for(entered.wait(), 2)
        blocked = await investigate(client, sibling)
        assert blocked.status_code == 429 and blocked.headers["retry-after"] == str(delay)
        assert github.calls.count(REPO) == 1
    finally:
        release.set()
        result = await pending
    if status == 200:
        assert result.status_code == 200
    else:
        assert result.status_code == 429 and result.headers["retry-after"] == str(delay - 4)
    assert (await investigate(client, sibling)).headers["retry-after"] == str(delay - 4)
    clock.sleep(delay - 4)
    assert (await investigate(client, sibling)).status_code == 200


async def test_short_retry_blocks_other_lookups_until_the_retry_deadline(client, github, clock, monkeypatch):
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()
    advance = clock.sleep

    def pause(seconds):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        advance(seconds)

    monkeypatch.setattr(clock, "sleep", pause)
    responses = iter([httpx.Response(429, headers={"Retry-After": "2"}), github.routes[ROOT]])
    github.routes[ROOT] = lambda request: next(responses)
    sibling = github.add_issue(24)
    pending = asyncio.create_task(investigate(client))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        paused = await investigate(client, sibling)
        assert paused.status_code == 429 and paused.headers["retry-after"] == "2"
        assert paused.json()["error"]["retry_after_seconds"] == 2
        assert github.calls == [REPO, ROOT]
    finally:
        release.set()
        result = await pending
    assert result.status_code == 200 and github.calls.count(ROOT) == 2
    assert (await investigate(client, sibling)).status_code == 200


async def test_overlapping_rate_limits_advertise_longest_remaining_wait(client, github, clock):
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()

    def shorter(request):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return httpx.Response(429, headers={"Retry-After": "10"})

    github.routes[ROOT] = shorter
    sibling = github.add_issue(24)
    github.routes[REPO + "/issues/24"] = httpx.Response(429, headers={"Retry-After": "125"})
    pending = asyncio.create_task(investigate(client))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert (await investigate(client, sibling)).headers["retry-after"] == "125"
        clock.sleep(2.5)
    finally:
        release.set()
        limited = await pending
    for response in (limited, await investigate(client)):
        assert response.status_code == 429 and response.headers["retry-after"] == "123"
        assert response.json()["error"]["retry_after_seconds"] == 123


@pytest.mark.parametrize("status", [403, 429])
async def test_cooldown_headers_survive_unusable_rate_limit_body(client, github, status):
    github.routes[ROOT] = httpx.Response(
        status, stream=httpx.ByteStream(b"bad"), headers={"Content-Encoding": "gzip", "Retry-After": "75"},
    )
    for url in (URL, github.add_issue(24)):
        response = await investigate(client, url)
        assert response.status_code == 429 and response.headers["retry-after"] == "75"
        assert response.json()["error"]["retry_after_seconds"] == 75
    assert github.calls == [REPO, ROOT]


@pytest.mark.parametrize("elapsed,expected", [(0.5, "3"), (4, "1")])
async def test_finishing_other_sources_does_not_restart_a_cooldown(client, github, clock, elapsed, expected):
    github.routes[ROOT + "/comments"] = httpx.Response(403, headers={
        "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(clock.time()) + 3),
    })

    def delayed_timeline(request):
        clock.sleep(elapsed)
        return []

    github.routes[ROOT + "/timeline"] = delayed_timeline
    response = await investigate(client)
    assert response.status_code == 429 and response.headers["retry-after"] == expected
    assert response.json()["error"]["retry_after_seconds"] == int(expected)
    clock.sleep(max(0, 3 - elapsed))
    assert (await investigate(client, github.add_issue(24))).status_code == 200


@pytest.mark.parametrize("error,status", [(httpx.ReadTimeout, 504), (httpx.DecodingError, 200)])
async def test_exhausted_quota_survives_an_unreadable_success_body(client, github, error, status):
    class Unreadable(httpx.SyncByteStream):
        def __iter__(self):
            raise error("mocked")

    github.routes[ROOT + "/timeline"] = httpx.Response(
        200, stream=Unreadable(), headers={"X-RateLimit-Remaining": "0"},
    )
    response = await investigate(client)
    assert response.status_code == status
    assert response.json()["result"]["status"] == "gray"
    paused = await investigate(client, github.add_issue(24))
    assert paused.status_code == 429 and paused.headers["retry-after"] == "60"
    assert github.calls.count(REPO) == 1


@pytest.mark.parametrize("path,error", [
    (ROOT, httpx.ConnectTimeout), (ROOT + "/comments", httpx.ReadTimeout),
    (ROOT + "/timeline", httpx.WriteTimeout), ("IssueLinks:23", httpx.PoolTimeout),
    (ROOT, httpx.TimeoutException),
])
async def test_httpx_timeouts_are_bounded_uncached_and_gray(client, github, path, error):
    github.routes[path] = error("private-error")
    response = await investigate(client)
    failure = Failure.model_validate_json(response.content)
    assert response.status_code == 504 and failure.error.code == "upstream_timeout"
    assert failure.result.status == "gray" and failure.result.cache.expires_at is None
    assert failure.result.retrieval_status == ("failed" if path == ROOT else "partial")
    assert github.calls.count(path) == 3 and "private-error" not in response.text


@pytest.mark.parametrize("status", [408, 504])
async def test_upstream_http_timeouts_are_timeouts(client, github, status):
    github.routes[ROOT] = httpx.Response(status)
    response = await investigate(client)
    assert response.status_code == 504 and response.json()["error"]["code"] == "upstream_timeout"
    assert response.json()["result"]["status"] == "gray"


async def test_total_budget_expires_during_stream_and_closes_it(client, github, clock):
    closed = []

    class SlowStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"["
            clock.sleep(17)
            yield b"]"

        def close(self):
            closed.append(True)

    github.routes[ROOT + "/comments"] = httpx.Response(200, stream=SlowStream())
    response = await investigate(client)
    assert response.status_code == 504 and response.json()["result"]["status"] == "gray"
    assert closed and github.calls[-1] == ROOT + "/comments"


async def test_total_budget_includes_end_of_final_stream(client, github, clock):
    payload = json.dumps(github.routes["IssueLinks:23"]).encode()

    class SlowEnd(httpx.SyncByteStream):
        def __iter__(self):
            yield payload
            clock.sleep(17)

    github.routes["IssueLinks:23"] = httpx.Response(200, stream=SlowEnd())
    response = await investigate(client)
    assert response.status_code == 504 and response.json()["result"]["status"] == "gray"
    assert response.json()["result"]["cache"]["expires_at"] is None


async def test_late_completion_cannot_win_response_deadline_race(github, clock):
    class LateClose(httpx.MockTransport):
        def close(self):
            clock.sleep(21)

    service = InvestigationService(TOKEN, lambda: LateClose(github.handle))
    response = await service.investigate(IssueRequest(url=URL))
    assert response.status_code == 504 and response.result is None
    assert not service._cache and not service._active and not service._revoked


@pytest.mark.parametrize("limit", ["calls", "bytes", "encoding"])
async def test_transport_budgets_never_allow_false_completeness(client, github, monkeypatch, limit):
    if limit == "calls":
        monkeypatch.setattr("api.lookup.MAX_CALLS", 2)
    elif limit == "bytes":
        monkeypatch.setattr("api.lookup.MAX_BYTES", 1024)
        github.routes[ROOT + "/comments"] = httpx.Response(200, content=b" " * 1024 + b"[]")
    else:
        github.routes[ROOT + "/timeline"] = httpx.Response(
            200, stream=httpx.ByteStream(b"secret"), headers={"content-encoding": "gzip"},
        )
    response = await investigate(client)
    result = response.json()["result"]
    assert result["retrieval_status"] == "partial" and result["status"] == "gray"
    assert result["cache"]["expires_at"] is None
    if limit == "calls":
        assert github.calls == [REPO, ROOT]
    elif limit == "bytes":
        assert github.calls == [REPO, ROOT, ROOT + "/comments"]


async def test_oversized_timeline_page_cannot_discover_prs_past_the_limit(client, github):
    path = add_pr(github.routes, "other/library")
    events = [{"event": "labeled", "id": i} for i in range(100)]
    events.append({"event": "cross-referenced", "source": {
        "issue": {"pull_request": {"url": f"https://api.github.com{path}"}},
    }})
    github.routes[ROOT + "/timeline"] = events
    response = await investigate(client)
    result = Success.model_validate_json(response.content).result
    assert result.retrieval_status == "partial" and result.status == "gray"
    assert not result.cache.hit and result.cache.expires_at is None
    assert github.calls == [REPO, ROOT, ROOT + "/comments", ROOT + "/timeline", "IssueLinks:23"]


async def test_oversized_graphql_connection_cannot_discover_prs_past_the_limit(client, github):
    add_pr(github.routes, "other/library")
    links = github.routes["IssueLinks:23"]["data"]["repository"]["issue"]["closedByPullRequestsReferences"]
    nodes = [{"number": i + 1, "repository": {"visibility": "PRIVATE", "nameWithOwner": "private/repo"}}
             for i in range(20)]
    nodes.append({"number": 5, "repository": {"visibility": "PUBLIC", "nameWithOwner": "other/library"}})
    links.update(nodes=nodes, totalCount=len(nodes))
    result = Success.model_validate_json((await investigate(client)).content).result
    assert result.retrieval_status == "partial" and result.status == "gray"
    assert not result.cache.hit and result.cache.expires_at is None
    assert github.calls == [REPO, ROOT, ROOT + "/comments", ROOT + "/timeline", "IssueLinks:23"]


async def test_oversized_root_is_an_upstream_failure(client, github, monkeypatch):
    monkeypatch.setattr("api.lookup.MAX_BYTES", 100)
    response = await investigate(client)
    assert response.status_code == 502 and response.json()["error"]["code"] == "upstream_error"
    assert response.json()["result"]["cache"]["expires_at"] is None


@pytest.mark.parametrize("url", ["http://api.github.com", "https://api.github.com:444",
                                 "https://name@api.github.com", "https://elsewhere.invalid"])
async def test_transport_pins_https_origin_even_if_called_directly(github, url):
    with BoundedTransport(github.transport()) as transport, pytest.raises(ValueError, match="origin"):
        transport.handle_request(httpx.Request("GET", url))
    assert not github.calls


async def test_full_capacity_and_duplicate_requests_do_not_block_health(client, github):
    loop = asyncio.get_running_loop()
    entered = [asyncio.Event(), asyncio.Event()]
    release = threading.Event()
    second, third = github.add_issue(24), github.add_issue(25)

    def block(request):
        loop.call_soon_threadsafe(entered[github.calls.count(REPO) - 1].set)
        assert release.wait(5)
        return {"full_name": "acme/widget", "private": False}

    github.routes[REPO] = block
    tasks = []
    try:
        for index, url in enumerate((URL, second)):
            tasks.append(asyncio.create_task(investigate(client, url)))
            await asyncio.wait_for(entered[index].wait(), 2)
            refused = await investigate(client, URL if index == 0 else third)
            assert refused.status_code == 503 and refused.headers["retry-after"] == "1"
            assert refused.json()["error"]["code"] == "busy"
        assert (await client.get("/health")).status_code == 200
        assert github.calls == [REPO, REPO]
    finally:
        release.set()
        results = await asyncio.gather(*tasks)
    assert all(r.status_code == 200 for r in results)


@pytest.mark.parametrize("disconnect", [False, True])
async def test_slow_worker_keeps_its_slot_and_cannot_publish_late_green(github, monkeypatch, disconnect):
    monkeypatch.setattr("api.service.MAX_ACTIVE", 1)
    monkeypatch.setattr("api.service.RESPONSE_TIMEOUT", 2 if disconnect else 0.05)
    service = InvestigationService(TOKEN, github.transport)
    target = IssueRequest(url=URL)
    other = IssueRequest(url=github.add_issue(24))
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()
    original = github.routes[ROOT]

    def pause(request):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return original

    github.routes[ROOT] = pause
    task = asyncio.create_task(service.investigate(target))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        if disconnect:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            result = await task
            assert result.status_code == 504 and result.result is None
        assert (await service.investigate(other)).error.code == "busy"
        assert github.calls == [REPO, ROOT]
    finally:
        release.set()
        await asyncio.gather(*service._active.values())
    github.routes[ROOT] = httpx.Response(404)
    assert (await service.investigate(target)).status_code == 404
    assert github.calls.count(ROOT) == 2


async def test_http_disconnect_after_body_stops_further_calls_and_cache(github, monkeypatch):
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()
    original = github.routes[ROOT]
    service = InvestigationService(TOKEN, github.transport)
    monkeypatch.setattr("api.app.InvestigationService", lambda *args: service)

    def pause(request):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return original

    body = {"type": "http.request", "body": json.dumps({"url": URL}).encode(), "more_body": False}
    messages = [body]

    async def receive():
        if messages:
            return messages.pop()
        await entered.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        pass

    github.routes[ROOT] = pause
    scope = {
        "type": "http", "method": "POST", "path": ENDPOINT, "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    try:
        await asyncio.wait_for(create_app()(scope, receive, send), 2)
        assert (await service.investigate(IssueRequest(url=URL))).error.code == "busy"
    finally:
        release.set()
        await asyncio.gather(*service._active.values())
    assert github.calls == [REPO, ROOT]
    github.routes[ROOT] = httpx.Response(404)
    assert (await service.investigate(IssueRequest(url=URL))).status_code == 404
