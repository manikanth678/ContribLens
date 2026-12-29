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
    if isinstance(error, httpx.HTTPStatusError) and not error.response.is_success:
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


def collect_records(rows, source, errors, parse):
    """Isolate malformed siblings without losing valid records on any page."""
    records = []
    for index, row in enumerate(rows):
        try:
            item = parse(row)
        except (KeyError, ValueError, TypeError, AttributeError) as error:
            if errors is None:
                raise
            errors.append(fetch_error(f"{source}[{index}]", error))
            continue
        if item is not None:
            records.append(item)
    return records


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
    except (ValueError, OverflowError, TypeError, OSError):
        delays.append(60)
    try:
        if headers.get("x-ratelimit-remaining") == "0" and "x-ratelimit-reset" in headers:
            delays.append(int(headers["x-ratelimit-reset"]) - time.time())
    except (ValueError, OverflowError):
        delays.append(60)
    if not delays:
        return None
    # A far-future header must not overflow the monotonic clock.
    wait = max(0, *delays)
    return wait if wait < 10**12 else float("inf")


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
        path = _validate_url(endpoint).path
        for attempt in range(3):
            if time.monotonic() < self._blocked_until:
                raise GitHubRateLimitError(
                    "GitHub API cooldown active", request=self._limited.request,
                    response=self._limited,
                )
            try:
                if payload is None:
                    request = self.client.build_request("GET", endpoint, params=params)
                    # A token-scoped timeline can omit public cross-references
                    # or include non-public events. Request the public view.
                    if path.endswith("/timeline"):
                        request.headers.pop("authorization", None)
                    response = self.client.send(request)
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
                self._blocked_until = time.monotonic() + max(wait, 1)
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
            if status != 200:
                raise httpx.HTTPStatusError("Unexpected GitHub response",
                                            request=response.request, response=response)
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
        path = urlsplit(endpoint).path
        allowed = {path.lower()}
        parts = path.split("/", 4)
        if len(parts) == 5 and parts[1] == "repos":
            repo_id = self.require_public(parts[2], parts[3]).get("id")
            if type(repo_id) is int:
                allowed.add(f"/repositories/{repo_id}/{parts[4]}".lower())
        for _ in range(self.max_pages):
            response = self._request(endpoint, query)
            yield response.json()
            links = response.links
            if "link" in response.headers and (not links or links.keys() - {"first", "last", "prev", "next"}):
                raise ValueError("Invalid pagination relations")
            link = links.get("next")
            if link is None:
                if "last" in links:
                    last = httpx.URL(links["last"]["url"]).params.get("page", "0")
                    if int(last) != int(query.get("page", 1)):
                        raise ValueError("Missing next page")
                return
            # Reuse the original endpoint and filters, even for numeric repository links.
            url = link.get("url")
            parsed = _validate_url(url)
            pagination = httpx.URL(url).params
            page = int(query.get("page", 1)) + 1
            if (not parsed.netloc or parsed.path.lower() not in allowed
                    or pagination.get_list("page") != [str(page)]
                    or pagination.get_list("per_page") not in ([], [str(query["per_page"])])):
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
                        or type(page.get("total_count")) is not int or page["total_count"] < 0):
                    raise ValueError("Malformed GitHub search results")
                result["total_count"] = page["total_count"]
                result["incomplete_results"] |= page["incomplete_results"]
                result["items"].extend(page["items"][:limit - len(result["items"])])
                if len(result["items"]) == limit:
                    break
        except (ValueError, httpx.HTTPError, httpx.InvalidURL):
            if not result["items"]:
                raise
            result["incomplete_results"] = True
        if len(result["items"]) < min(limit, result["total_count"]):
            result["incomplete_results"] = True
        return result

    def close(self):
        self.client.close()
