"""Synchronous investigation work, run off the ASGI event loop."""

import logging
import math
import re
from collections.abc import Callable
from contextlib import closing
from contextvars import ContextVar
from datetime import UTC, datetime
from threading import Event
from time import monotonic

import httpx

from api.models import PROBLEMS, CacheInfo, Failure, Investigation, Success, failure
from backend.github_client import (
    GitHubClient,
    RequestBudgetError,
    UnreadableGitHubResponse,
    observe_quota_headers,
)
from backend.inputs import parse_issue
from backend.retriever import retrieve_evidence
from engine.classifier import classify_if_complete
from engine.schema import SchemaError, parse_iso, validate_evidence

GITHUB_BUDGET = 16.0
MAX_CALLS = 40
MAX_BYTES = 8 * 1024 * 1024
WEB_ORIGIN = re.compile(r"^https://github\.com/", re.IGNORECASE | re.ASCII)
GITHUB_CREDENTIAL = re.compile(r"(?:gh[pousr]_|github_pat_)[\w-]{36,}", re.IGNORECASE | re.ASCII)


# HTTPX logs URLs at INFO, including failed visibility checks. Suppress HTTP
# traces only inside an API lookup, even if the surrounding app enables DEBUG.
_in_lookup = ContextVar("contriblens_lookup", default=False)


def _outside_lookup(record: logging.LogRecord) -> bool:
    return not _in_lookup.get()


for _name in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2"):
    logging.getLogger(_name).addFilter(_outside_lookup)


class BoundedTransport(httpx.BaseTransport):
    """One investigation's wire limits, including retries and streamed responses."""

    def __init__(self, inner: httpx.BaseTransport, stop: Event | None = None,
                 on_cooldown: Callable[[float], None] | None = None):
        self.inner = inner
        self.stop = stop
        self.on_cooldown = on_cooldown
        self.deadline = monotonic() + GITHUB_BUDGET
        self.calls_left = MAX_CALLS
        self.bytes_left = MAX_BYTES

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.scheme != "https" or url.netloc != b"api.github.com" or url.userinfo:
            raise ValueError("Unexpected GitHub origin")
        if monotonic() >= self.deadline or (self.stop and self.stop.is_set()):
            raise RequestBudgetError("GitHub deadline exceeded")
        if self.calls_left <= 0:
            raise httpx.HTTPError("GitHub request limit exceeded")
        if self.bytes_left <= 0:
            raise httpx.DecodingError("GitHub response limit exceeded")
        self.calls_left -= 1
        request.headers.pop("cookie", None)
        request.headers["accept-encoding"] = "identity"
        with closing(self.inner.handle_request(request)) as response:
            extensions = observe_quota_headers(response, self.on_cooldown)
            # There is no useful diagnostic body on a missing resource. Waiting
            # for it would leave older reports available after a known 404/410.
            if response.status_code in (404, 410):
                return _status_only(request, response, extensions)
            try:
                data = self._read(response)
            except (httpx.HTTPError, RequestBudgetError) as error:
                if extensions or response.status_code == 403:
                    raise UnreadableGitHubResponse(_status_only(request, response, extensions), error) from error
                raise
            return httpx.Response(response.status_code, headers=response.headers, content=data, extensions=extensions)

    def _read(self, response: httpx.Response) -> bytes:
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise httpx.DecodingError("Unexpected GitHub content encoding")
        data = bytearray()
        for chunk in response.iter_bytes():
            if monotonic() >= self.deadline:
                raise RequestBudgetError("GitHub deadline exceeded")
            self.bytes_left -= len(chunk)
            if self.bytes_left < 0:
                raise httpx.DecodingError("GitHub response limit exceeded")
            data.extend(chunk)
        # Receiving the terminating chunk can itself take the stream past budget.
        if monotonic() >= self.deadline:
            raise RequestBudgetError("GitHub deadline exceeded")
        return bytes(data)

    def close(self) -> None:
        self.inner.close()


def _status_only(request: httpx.Request, response: httpx.Response, extensions: dict) -> httpx.Response:
    keys = ("retry-after", "x-ratelimit-remaining", "x-ratelimit-reset")
    headers = {key: response.headers[key] for key in keys if key in response.headers}
    return httpx.Response(response.status_code, request=request, headers=headers, extensions=extensions)


def _project(url: str, evidence: dict, cooldown: int) -> Success | Failure:
    """Only return the guarded decision and public links, never the raw envelope."""
    now = datetime.now(UTC)
    state = evidence["retrieval_status"]
    if state != "failed" and evidence["issue"]["html_url"].lower() != url:
        return failure("upstream_error")
    if state == "complete":
        # The engine also supports legacy files. Only the rich collector contract
        # can establish coverage for a live, cacheable API response.
        try:
            validate_evidence(evidence, now=now)
            if "pr_discovery_scope" not in evidence:
                raise SchemaError("Missing discovery scope")
            # The classifier interpolates these names into public assignment reasons.
            if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,100}(?:\[bot\])?", login)
                   for login in evidence["issue"]["assignees"]):
                raise SchemaError("Invalid GitHub assignee")
        except SchemaError:
            state = "partial"
            evidence = {**evidence, "retrieval_status": state}

    decision = classify_if_complete(evidence, now=now, raise_on_error=True)
    errors = evidence["errors"]
    kinds = {err.get("error") for err in errors if isinstance(err, dict)}
    statuses = {err.get("status") for err in errors if isinstance(err, dict)}
    code = None
    if state == "failed" and "PublicRepositoryError" in kinds:
        code = "issue_unavailable"
    elif "GitHubRateLimitError" in kinds or 429 in statuses:
        code = "github_rate_limited"
    elif statuses & {408, 504} or kinds & {
        "RequestBudgetError", "TimeoutException", "ReadTimeout", "ConnectTimeout", "WriteTimeout", "PoolTimeout",
    }:
        code = "upstream_timeout"
    elif state == "failed":
        # A private root, a missing root and an issue number belonging to a PR
        # must not disclose which resources a server credential can see.
        unavailable = statuses & {403, 404, 410} or "ValueError" in kinds
        code = "issue_unavailable" if unavailable else "upstream_error"

    reasons, links = decision["reasons"], decision["evidence_urls"]
    if state == "partial":
        # A secondary visibility check may have failed after PR discovery.
        reasons = ["Evidence retrieval was partial; some sources could not be verified."]
        if code:
            reasons.append(PROBLEMS[code][1])
        elif 404 in statuses:
            reasons.append("A secondary GitHub resource was unavailable.")
        links = [url]
    elif state == "failed":
        reasons, links = [PROBLEMS[code][1]], []
    else:
        # The evidence contract compares GitHub hosts case-insensitively.
        links = [WEB_ORIGIN.sub("https://github.com/", link) for link in links]
    report = Investigation(
        status=decision["status"], reasons=reasons, evidence_urls=links,
        next_action=decision["next_action"], retrieval_status=state,
        fetched_at=parse_iso(evidence["fetched_at"]), cache=CacheInfo(hit=False, expires_at=None),
    )
    if code:
        # GitHubClient already applies the fallback for missing reset headers.
        # A known deadline may have elapsed while other sources finished.
        retry = max(1, cooldown) if code == "github_rate_limited" else None
        return failure(code, result=report, retry_after=retry)
    return Success(result=report)


def lookup(url: str, token: str, transport: httpx.BaseTransport, *, stop: Event,
           on_cooldown: Callable[[float], None], on_unavailable: Callable[[str], None]) -> Success | Failure:
    owner, repo, number = parse_issue(url)
    marker = _in_lookup.set(True)
    try:
        with closing(GitHubClient(
            token=token, transport=BoundedTransport(transport, stop, on_cooldown), trust_env=False,
            timeout=5, budget=GITHUB_BUDGET, max_pages=3,
            on_cooldown=on_cooldown, on_unavailable=on_unavailable,
        )) as client:
            evidence = retrieve_evidence(f"{owner}/{repo}", number, client=client)
            # Quota may run out on a successful response. Keep only the duration.
            wait = math.ceil(min(client.cooldown_seconds, 86400))
    finally:
        _in_lookup.reset(marker)
    response = _project(url, evidence, wait)
    report = response.result
    # Even a syntactically valid login or repository name can contain a credential.
    if report and any(token in value or GITHUB_CREDENTIAL.search(value)
                      for value in (*report.reasons, *report.evidence_urls)):
        return failure("upstream_error")
    return response
