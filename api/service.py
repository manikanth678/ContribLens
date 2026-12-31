"""Single-process admission, quota and cache state owned by the ASGI event loop."""

import asyncio
import math
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Event
from time import monotonic

import httpx

from api.lookup import lookup
from api.models import CacheInfo, Failure, Investigation, IssueRequest, Success, failure

MAX_ACTIVE = 2
MAX_PER_MINUTE = 12
MAX_ENTRIES = 128
CACHE_SECONDS = 60
RESPONSE_TIMEOUT = 20.0


class InvestigationService:
    def __init__(self, token: str, transport_factory: Callable[[], httpx.BaseTransport] | None = None):
        self._token = token
        self._transport = transport_factory or (lambda: httpx.HTTPTransport(trust_env=False))
        self._cache: OrderedDict[str, tuple[float, Investigation]] = OrderedDict()
        self._active: dict[str, asyncio.Task] = {}
        self._revoked: dict[str, set[str]] = {}
        self._starts: deque[float] = deque()
        self._blocked_until = 0.0

    @property
    def ready(self) -> bool:
        return bool(self._token) and self._token.isascii() and all("!" <= c <= "~" for c in self._token)

    def _cached(self, url: str, now: float) -> Success | None:
        item = self._cache.get(url)
        if item is None:
            return None
        deadline, report = item
        expires = report.cache.expires_at
        if expires is None or now >= deadline or datetime.now(UTC) >= expires:
            del self._cache[url]
            return None
        self._cache.move_to_end(url)
        cache = report.cache.model_copy(update={"hit": True})
        return Success(result=report.model_copy(update={"cache": cache}))

    def _remember(self, url: str, response: Success) -> Success:
        report = response.result
        prefix = url.rsplit("/issues/", 1)[0] + "/"
        if (report.retrieval_status != "complete"
                or any(not link.lower().startswith(prefix) for link in report.evidence_urls)):
            return response
        expires = report.fetched_at + timedelta(seconds=CACHE_SECONDS)
        remaining = (expires - datetime.now(UTC)).total_seconds()
        if not 0 < remaining <= CACHE_SECONDS:
            return response
        cache = CacheInfo(hit=False, expires_at=expires)
        report = report.model_copy(update={"cache": cache})
        if len(report.model_dump_json().encode()) > 16384:
            return response
        self._cache[url] = (monotonic() + remaining, report)
        if len(self._cache) > MAX_ENTRIES:
            self._cache.popitem(last=False)
        return Success(result=report)

    def _invalidate(self, slug: str) -> None:
        prefix = f"https://github.com/{slug.lower()}/"
        for key in list(self._cache):
            if key.startswith(prefix):
                del self._cache[key]
        # Remember revocations only for the bounded set of pending responses.
        # Older workers must not publish links or repopulate this repository.
        for revoked in self._revoked.values():
            revoked.add(prefix)

    def _pause(self, until: float) -> None:
        self._blocked_until = max(self._blocked_until, min(until, monotonic() + 86400))

    def _fetch(self, url: str, stop: Event, loop: asyncio.AbstractEventLoop):
        return lookup(
            url, self._token, self._transport(), stop=stop,
            on_cooldown=partial(loop.call_soon_threadsafe, self._pause),
            on_unavailable=partial(loop.call_soon_threadsafe, self._invalidate),
        )

    async def _run(self, url: str, stop: Event) -> Success | Failure:
        try:
            response = await asyncio.to_thread(self._fetch, url, stop, asyncio.get_running_loop())
            if isinstance(response, Failure) and response.error.code == "issue_unavailable":
                # A missing root may indicate a repository visibility change.
                self._invalidate(url.removeprefix("https://github.com/").rsplit("/issues/", 1)[0])
            return response
        except (TimeoutError, httpx.TimeoutException):
            return failure("upstream_timeout")
        except httpx.HTTPError:
            return failure("upstream_error")
        except Exception:  # noqa: BLE001 - detached tasks must consume unexpected exceptions too
            # Never let a worker exception with request data reach ASGI logs.
            return failure("internal_error")

    async def investigate(self, issue: IssueRequest, *, disconnect: asyncio.Future | None = None) -> Success | Failure:
        if not self.ready:
            return failure("not_ready")
        url, now = issue.url, monotonic()
        if cached := self._cached(url, now):
            return cached
        if self._blocked_until > now:
            return failure("github_rate_limited", retry_after=math.ceil(self._blocked_until - now))
        if url in self._active or len(self._active) >= MAX_ACTIVE:
            return failure("busy", retry_after=1)
        while self._starts and self._starts[0] <= now - 60:
            self._starts.popleft()
        if len(self._starts) >= MAX_PER_MINUTE:
            return failure("rate_limited", retry_after=max(1, math.ceil(self._starts[0] + 60 - now)))
        self._starts.append(now)
        # No await between admission and reservation. A timeout or cancellation
        # cannot free a slot while its synchronous GitHub calls are still running.
        stop = Event()
        revoked = self._revoked[url] = set()
        task = self._active[url] = asyncio.create_task(self._run(url, stop))
        try:
            # asyncio.wait leaves the worker running on timeout, disconnect or cancellation.
            waiting = (task,) if disconnect is None else (task, disconnect)
            done, _ = await asyncio.wait(waiting, timeout=RESPONSE_TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
            if disconnect in done:
                return failure("request_timeout")
            # A delayed event loop may observe completion and timeout together.
            if task not in done or monotonic() - now >= RESPONSE_TIMEOUT:
                return failure("upstream_timeout")
            response = task.result()
            if revoked and response.result and response.result.retrieval_status != "failed":
                prefixes = tuple(revoked)
                if url.startswith(prefixes):
                    return failure("issue_unavailable")
                if any(link.lower().startswith(prefixes) for link in response.result.evidence_urls):
                    return failure("upstream_error")
            if isinstance(response, Success):
                return self._remember(url, response)
            if response.error.code == "github_rate_limited":
                # Use the shared absolute deadline. Rounding a wait for the wire
                # must never extend the actual cooldown.
                wait = max(1, math.ceil(self._blocked_until - monotonic()))
                return failure("github_rate_limited", result=response.result, retry_after=wait)
            return response
        finally:
            del self._revoked[url]
            if task.done():
                del self._active[url]
            else:
                stop.set()
                task.add_done_callback(lambda _: self._active.pop(url))
