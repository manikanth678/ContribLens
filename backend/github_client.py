import os
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv

from backend.inputs import parse_repository


class GitHubRateLimitError(httpx.HTTPStatusError):
    pass


class PaginationLimitError(ValueError):
    pass


class PublicRepositoryError(ValueError):
    pass


def fetch_error(source, error):
    detail = {"source": source, "error": type(error).__name__}
    if isinstance(error, httpx.HTTPStatusError):
        detail["status"] = error.response.status_code
    return detail


class PartialPageError(ValueError):
    def __init__(self, items, cause):
        super().__init__("Incomplete GitHub collection")
        self.items = items
        self.cause = cause


def collect_pages(client, endpoint, source, errors):
    """Only return a truncated collection when its caller records the failure."""
    try:
        return client.get_paginated(endpoint)
    except PartialPageError as error:
        if errors is None:
            raise
        errors.append(fetch_error(source, error.cause))
        return error.items


def _validate_url(endpoint):
    if not isinstance(endpoint, str) or "\\" in endpoint or any(c.isspace() for c in endpoint):
        raise ValueError("Invalid GitHub endpoint")
    url = urlsplit(endpoint)
    if not (endpoint.startswith("/") and not endpoint.startswith("//")):
        if url.scheme != "https" or url.netloc != "api.github.com":
            raise ValueError("Invalid GitHub API host")
    if url.fragment or "%" in url.path or any(p in (".", "..") for p in url.path.split("/")):
        raise ValueError("Invalid GitHub path")
    return url


def _retry_delay(response):
    headers = response.headers
    delays = []
    try:
        retry = headers.get("retry-after")
        if retry is not None:
            delays.append(int(retry) if retry.isdecimal()
                          else parsedate_to_datetime(retry).timestamp() - time.time())
        if headers.get("x-ratelimit-remaining") == "0" and "x-ratelimit-reset" in headers:
            delays.append(int(headers["x-ratelimit-reset"]) - time.time())
    except (ValueError, OverflowError, TypeError, OSError):
        return 60
    return max(0, *delays) if delays else None


class GitHubClient:
    def __init__(self, *, transport=None, max_pages=10):
        if type(max_pages) is not int or not 1 <= max_pages <= 100:
            raise ValueError("max_pages must be between 1 and 100")
        load_dotenv()
        self.headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
        }
        token = os.getenv("GITHUB_TOKEN", "").strip()
        self.authenticated = bool(token)
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.client = httpx.Client(
            base_url="https://api.github.com", headers=self.headers,
            timeout=15.0, follow_redirects=False, transport=transport,
        )
        self.max_pages = max_pages
        self._public = {}
        self._blocked_until = 0

    def _request(self, endpoint, params=None, *, payload=None):
        _validate_url(endpoint)
        for attempt in range(3):
            if time.monotonic() < self._blocked_until:
                raise GitHubRateLimitError(
                    "GitHub API cooldown active", request=self._limited.request,
                    response=self._limited,
                )
            try:
                if payload is None:
                    response = self.client.get(endpoint, params=params)
                else:
                    response = self.client.post(endpoint, json=payload)
            except httpx.TransportError:
                if attempt == 2:
                    raise
                time.sleep(0.25 * 2**attempt)
                continue

            status = response.status_code
            delay = _retry_delay(response)
            exhausted = response.headers.get("x-ratelimit-remaining") == "0"
            limited = status == 429 or (status == 403 and (
                exhausted or "retry-after" in response.headers or
                "rate limit" in response.text.lower()
            ))
            if limited or exhausted or (status >= 500 and delay is not None):
                wait = delay if delay is not None else 60
                if (limited or status >= 500) and attempt < 2 and wait <= 2:
                    time.sleep(max(0.25, wait))
                    continue
                self._blocked_until = time.monotonic() + wait
                self._limited = response
                if limited:
                    raise GitHubRateLimitError(
                        "GitHub API rate limit reached", request=response.request,
                        response=response,
                    )
            elif status >= 500 and attempt < 2:
                time.sleep(0.25 * 2**attempt)
                continue
            response.raise_for_status()
            return response

    def require_public(self, owner, repo):
        owner, repo = parse_repository(f"{owner}/{repo}")
        key = f"{owner}/{repo}".lower()
        if key not in self._public:
            data = self._request(f"/repos/{owner}/{repo}").json()
            if (not isinstance(data, dict) or data.get("private") is not False
                    or data.get("visibility", "public") != "public"
                    or str(data.get("full_name")).lower() != key):
                raise PublicRepositoryError("Expected a public GitHub repository")
            self._public[key] = data
        return self._public[key]

    def _check_resource(self, endpoint):
        path = _validate_url(endpoint).path.split("/")
        if len(path) > 4 and path[1] == "repos":
            self.require_public(path[2], path[3])

    def get(self, endpoint, params=None):
        self._check_resource(endpoint)
        data = self._request(endpoint, params).json()
        if isinstance(data, dict) and (data.get("private") or
                                      data.get("visibility", "public") != "public"):
            raise PublicRepositoryError("Expected public GitHub data")
        return data

    def graphql(self, query, variables):
        if not self.authenticated or not query.lstrip().startswith("query"):
            raise ValueError("Expected authenticated GitHub query")
        return self._request("/graphql", payload={"query": query, "variables": variables}).json()

    def _pages(self, endpoint, params):
        self._check_resource(endpoint)
        query = {"per_page": 100, **(params or {})}
        for _ in range(self.max_pages):
            response = self._request(endpoint, query)
            yield response.json()
            link = response.links.get("next")
            if link is None:
                return
            # Reuse the original endpoint and filters, even for numeric repository links.
            url = link.get("url")
            _validate_url(url)
            page = int(httpx.URL(url).params.get("page", "0"))
            if page != int(query.get("page", 1)) + 1:
                raise ValueError("Unexpected GitHub page")
            query["page"] = page
        raise PaginationLimitError("GitHub page limit exceeded")

    def get_paginated(self, endpoint, params=None):
        results = []
        try:
            for data in self._pages(endpoint, params):
                if not isinstance(data, list):
                    raise ValueError("Expected a list from GitHub API")
                results.extend(data)
        except (ValueError, httpx.HTTPError, httpx.InvalidURL) as error:
            if not results:
                raise
            raise PartialPageError(results, error) from error
        return results

    def search(self, endpoint, query, limit):
        if endpoint not in ("/search/issues", "/search/repositories") or not 1 <= limit <= 1000:
            raise ValueError("Invalid GitHub search")
        result = {"items": [], "incomplete_results": False, "total_count": 0}
        try:
            for page in self._pages(endpoint, {"q": query, "per_page": min(limit, 100)}):
                if (not isinstance(page, dict) or not isinstance(page.get("items"), list)
                        or type(page.get("incomplete_results")) is not bool
                        or type(page.get("total_count")) is not int):
                    raise ValueError("Malformed GitHub search results")
                result["total_count"] = page["total_count"]
                result["incomplete_results"] |= page["incomplete_results"]
                result["items"].extend(page["items"][:limit - len(result["items"])])
                if len(result["items"]) == limit:
                    break
        except PaginationLimitError:
            result["incomplete_results"] = True
        return result

    def close(self):
        self.client.close()
