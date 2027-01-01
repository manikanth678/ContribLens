import os
import re
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv

from backend.inputs import parse_issue, parse_repository, verify_source_url


class GitHubRateLimitError(httpx.HTTPStatusError):
    pass


class PaginationLimitError(ValueError):
    pass


class PublicRepositoryError(ValueError):
    pass


class RequestBudgetError(ValueError):
    """The investigation used up its time for starting new requests."""


class UnreadableGitHubResponse(httpx.HTTPError):
    """Preserve status and quota information even if the response body fails."""

    def __init__(self, response, cause):
        super().__init__("Unreadable GitHub response")
        self.response = response
        self.cause = cause


def check_public_record(record, slug=None):
    """Reject contradictory REST metadata before projecting fields out of a record."""
    repository = record.get("repository")
    for item in (record, repository):
        if isinstance(item, dict) and (item.get("private", False) is not False
                                      or item.get("visibility", "public") != "public"):
            raise PublicRepositoryError("Expected public GitHub data")
    if slug and "repository_url" in record:
        verify_source_url(record["repository_url"], f"https://api.github.com/repos/{slug}")
    if slug and isinstance(repository, dict) and "full_name" in repository:
        if repository["full_name"].lower() != slug.lower():
            raise ValueError("Unexpected GitHub repository")


def fetch_error(source, error):
    detail = {"source": source, "error": type(error).__name__}
    if isinstance(error, httpx.HTTPStatusError) and not error.response.is_success:
        detail["status"] = error.response.status_code
        # A failed visibility preflight is not an observed root issue 404.
        path = error.request.url.path
        if source == "issue" and path.startswith("/repos/") and path.count("/") == 3:
            detail["source"] = "repository"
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


def observe_quota_headers(response, on_cooldown):
    """Pause admission before reading a slow body. Keep the original timing for HTTPX."""
    status, headers = response.status_code, response.headers
    if not (status == 429 or headers.get("x-ratelimit-remaining") == "0"
            or ("retry-after" in headers and (status == 403 or status >= 500))):
        return {}
    observed = time.monotonic()
    delay = _retry_delay(response)
    wait = delay if delay is not None else 60
    if on_cooldown:
        on_cooldown(observed + max(wait, 1))
    return {"github_quota": (observed, wait)}


def _quota_window(response):
    return response.extensions.get("github_quota") or (time.monotonic(), _retry_delay(response))


def _timeline_source_slug(issue):
    """Identify a repository for revocation only, even when full_name is absent."""
    repository = issue.get("repository")
    if isinstance(repository, dict) and repository.get("full_name"):
        return repository["full_name"]
    pr = issue.get("pull_request")
    if isinstance(pr, dict):
        url = pr.get("url")
        pattern = r"(?ai:https://api\.github\.com)/repos/([^/]+/[^/]+)/pulls/[1-9][0-9]{0,18}"
        match = re.fullmatch(pattern, url) if isinstance(url, str) else None
        return match[1] if match else None
    # Use the same issue parser as timeline_reference, including host casing
    # and comment anchors. Incoming API requests still require canonical URLs.
    try:
        owner, repo, _ = parse_issue(issue.get("html_url"))
    except ValueError:
        return None
    return f"{owner}/{repo}"


class GitHubClient:
    def __init__(self, *, transport=None, max_pages=10, token=None, timeout=15.0,
                 budget=180.0, trust_env=True, on_cooldown=None, on_unavailable=None):
        if type(max_pages) is not int or not 1 <= max_pages <= 100:
            raise ValueError("max_pages must be between 1 and 100")
        if not (0 < timeout <= 15 and 0 < budget <= 180):
            raise ValueError("Expected bounded request and investigation timeouts")
        self._timeout = timeout
        self._budget = budget
        self._on_cooldown = on_cooldown
        self._on_unavailable = on_unavailable
        # Only the CLI's default credential path reads a local .env file.
        if token is None:
            load_dotenv()
            token = os.getenv("GITHUB_TOKEN", "")
        self.headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
        }
        token = token.strip()
        self.authenticated = bool(token)
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.client = httpx.Client(
            base_url="https://api.github.com", headers=self.headers,
            timeout=timeout, follow_redirects=False, transport=transport, trust_env=trust_env,
        )
        self.max_pages = max_pages
        self._cooldowns = {}
        self.begin_investigation()

    def begin_investigation(self):
        """Recheck repository visibility for each case, retaining rate limits."""
        self._public = {}
        self._restricted = set()
        self._deadline = time.monotonic() + self._budget

    @property
    def cooldown_seconds(self) -> float:
        """Longest outstanding wait, without exposing responses or request headers."""
        until = max((end for end, _ in self._cooldowns.values()), default=0)
        return max(0, until - time.monotonic())

    def _block(self, resource, response, observed, delay):
        until = observed + max(delay, 1)
        self._cooldowns[resource] = (until, response)
        # A body can reveal a secondary limit or extend a header-only wait.
        if self._on_cooldown and response.extensions.get("github_quota") != (observed, delay):
            # Publish only the monotonic deadline, never the authenticated response.
            self._on_cooldown(until)

    def _request(self, endpoint, params=None, *, payload=None):
        path = _validate_url(endpoint).path
        anonymous = not self.authenticated or path.endswith("/timeline")
        resource = "graphql" if payload is not None else "search" if path.startswith("/search/") else "core"
        bucket = (anonymous, resource)
        for attempt in range(3):
            now = time.monotonic()
            for key in ("all", bucket):
                if key in self._cooldowns:
                    until, limited_response = self._cooldowns[key]
                    if now < until:
                        raise GitHubRateLimitError(
                            "GitHub API cooldown active", request=limited_response.request,
                            response=limited_response,
                        )
                    del self._cooldowns[key]
            timeout = min(self._timeout, self._deadline - now)
            if timeout <= 0:
                raise RequestBudgetError("Investigation time budget exhausted")
            body_error = None
            try:
                if payload is None:
                    request = self.client.build_request("GET", endpoint, params=params, timeout=timeout)
                    # A token-scoped timeline can omit public cross-references
                    # or include non-public events. Request the public view.
                    if path.endswith("/timeline"):
                        request.headers.pop("authorization", None)
                    response = self.client.send(request)
                else:
                    response = self.client.post(endpoint, json=payload, timeout=timeout)
            except UnreadableGitHubResponse as error:
                response, body_error = error.response, error.cause
            except httpx.TransportError:
                if attempt == 2:
                    raise
                time.sleep(0.25 * 2**attempt)
                continue

            status = response.status_code
            observed, delay = _quota_window(response)
            exhausted = response.headers.get("x-ratelimit-remaining") == "0"
            secondary = status in (403, 429) and "secondary rate limit" in response.text.lower()
            limited = status == 429 or (status == 403 and (
                exhausted or "retry-after" in response.headers or
                "rate limit" in response.text.lower()
            ))
            if limited or exhausted or (status >= 500 and delay is not None):
                wait = delay if delay is not None else 60
                if secondary and "retry-after" not in response.headers:
                    wait = max(60, wait)
                if (limited or status >= 500) and attempt < 2 and wait <= 2:
                    pause = max(0.25, wait)
                    if "github_quota" in response.extensions:
                        pause = max(0, observed + pause - time.monotonic())
                    time.sleep(pause)
                    continue
                # Primary limits are per credential/resource. A shared secondary
                # cooldown must still stop calls across all resources.
                primary = exhausted and not secondary and status != 429 and "retry-after" not in response.headers
                self._block(bucket if primary else "all", response, observed, wait)
                if limited:
                    raise GitHubRateLimitError(
                        "GitHub API rate limit reached", request=response.request,
                        response=response,
                    )
            elif status >= 500 and attempt < 2:
                time.sleep(0.25 * 2**attempt)
                continue
            response.raise_for_status()
            if body_error is not None:
                raise body_error
            if status != 200:
                raise httpx.HTTPStatusError("Unexpected GitHub response",
                                            request=response.request, response=response)
            return response

    def _mark_unavailable(self, key):
        if self._on_unavailable and key not in self._restricted:
            self._restricted.add(key)
            self._public.pop(key, None)
            self._on_unavailable(key)

    def require_public(self, owner, repo):
        owner, repo = parse_repository(f"{owner}/{repo}")
        key = f"{owner}/{repo}".lower()
        if key in self._restricted:
            raise PublicRepositoryError("Restricted GitHub repository")
        if key not in self._public:
            try:
                data = self._request(f"/repos/{owner}/{repo}").json()
            except httpx.HTTPStatusError as error:
                if (not isinstance(error, GitHubRateLimitError)
                        and error.response.status_code in (403, 404, 410)):
                    self._mark_unavailable(key)
                raise
            if (not isinstance(data, dict) or data.get("private") is not False
                    or data.get("visibility", "public") != "public"
                    or str(data.get("full_name")).lower() != key):
                self._mark_unavailable(key)
                raise PublicRepositoryError("Expected a public GitHub repository")
            self._public[key] = data
        return self._public[key]

    def _check_resource(self, endpoint):
        path = _validate_url(endpoint).path.split("/")
        if len(path) > 4 and path[1] == "repos":
            self.require_public(path[2], path[3])
            return f"{path[2]}/{path[3]}"

    def _observe_visibility(self, record, slug=None):
        """A record or its nested repository can revoke a public observation."""
        if not self._on_unavailable or not isinstance(record, dict):
            return
        if (record.get("private") is not True
                and record.get("visibility") not in ("PRIVATE", "INTERNAL", "private", "internal")):
            return
        name = slug or record.get("nameWithOwner") or record.get("full_name")
        try:
            owner, repo = parse_repository(name)
        except ValueError:
            return
        self._mark_unavailable(f"{owner}/{repo}".lower())

    def _observe_page(self, rows, slug):
        for row in rows:
            if not isinstance(row, dict):
                continue
            self._observe_visibility(row, slug)
            self._observe_visibility(row.get("repository"), slug)
            if row.get("event") != "cross-referenced":
                continue
            source = row.get("source")
            issue = source.get("issue") if isinstance(source, dict) else None
            if not isinstance(issue, dict):
                continue
            name = _timeline_source_slug(issue)
            self._observe_visibility(issue, name)
            self._observe_visibility(issue.get("repository"), name)
        if slug.lower() in self._restricted:
            raise PublicRepositoryError("Restricted GitHub repository")

    def get(self, endpoint, params=None):
        slug = self._check_resource(endpoint)
        data = self._request(endpoint, params).json()
        if isinstance(data, dict):
            if self._on_unavailable:
                self._observe_visibility(data, slug)
                self._observe_visibility(data.get("repository"), slug)
                if isinstance(data.get("base"), dict):
                    self._observe_visibility(data["base"].get("repo"), slug)
            check_public_record(data, slug)
        return data

    def graphql(self, query, variables):
        if not self.authenticated or not query.lstrip().startswith("query"):
            raise ValueError("Expected authenticated GitHub query")
        slug = None
        if self._on_unavailable and isinstance(variables, dict) and "owner" in variables and "repo" in variables:
            slug = f"{variables['owner']}/{variables['repo']}"
            if slug.lower() in self._restricted:
                raise PublicRepositoryError("Restricted GitHub repository")
        response = self._request("/graphql", payload={"query": query, "variables": variables})
        result = response.json()
        data = result.get("data") if isinstance(result, dict) else None
        repository = data.get("repository") if isinstance(data, dict) else None
        oversized = False
        if slug and isinstance(repository, dict):
            self._observe_visibility(repository, slug)
            issue = repository.get("issue")
            links = issue.get("closedByPullRequestsReferences") if isinstance(issue, dict) else None
            nodes = links.get("nodes") if isinstance(links, dict) else None
            if isinstance(nodes, list):
                limit = variables.get("limit", 0)
                oversized = len(nodes) > limit
                for node in nodes[:limit]:
                    if isinstance(node, dict):
                        self._observe_visibility(node.get("repository"))
        # GitHub can report GraphQL rate limits inside a successful HTTP response.
        errors = result.get("errors") if isinstance(result, dict) else None
        graphql_errors = [e for e in errors if isinstance(e, dict)] if isinstance(errors, list) else []
        secondary = any("secondary rate limit" in str(e.get("message", "")).lower() for e in graphql_errors)
        if secondary or any(e.get("type") == "RATE_LIMITED" for e in graphql_errors):
            observed, delay = _quota_window(response)
            wait = delay or 60
            if secondary and "retry-after" not in response.headers:
                wait = max(60, wait)
            self._block("all" if secondary else (False, "graphql"), response, observed, wait)
            # A partial response can also revoke the earlier REST visibility check.
            if isinstance(repository, dict) and repository.get("visibility") in ("PRIVATE", "INTERNAL"):
                raise PublicRepositoryError("Restricted GitHub repository")
            raise GitHubRateLimitError("GraphQL rate limit reached", request=response.request,
                                        response=response)
        if oversized:
            raise ValueError("Oversized GitHub link connection")
        return result

    def _pages(self, endpoint, params):
        slug = self._check_resource(endpoint)
        query = {"per_page": 100, **(params or {})}
        path = urlsplit(endpoint).path
        allowed = {path.lower()}
        parts = path.split("/", 4)
        if len(parts) == 5 and parts[1] == "repos":
            repo_id = self.require_public(parts[2], parts[3]).get("id")
            if type(repo_id) is int:
                allowed.add(f"/repositories/{repo_id}/{parts[4]}".lower())

        def linked_page(link):
            url = link.get("url")
            parsed = _validate_url(url)
            pagination = httpx.URL(url).params
            pages = pagination.get_list("page")
            if (not parsed.netloc or parsed.path.lower() not in allowed or len(pages) != 1
                    or not pages[0].isascii() or not pages[0].isdecimal()
                    or pages[0].startswith("0")
                    or pagination.get_list("per_page") not in ([], [str(query["per_page"])])):
                raise ValueError("Unexpected GitHub page")
            return int(pages[0])

        last = None
        for _ in range(self.max_pages):
            response = self._request(endpoint, query)
            data = response.json()
            oversized = isinstance(data, list) and len(data) > query["per_page"]
            if self._on_unavailable and slug and isinstance(data, list):
                # Only pass visibility-checked rows to API discovery. The CLI
                # retains all received rows in its partial evidence.
                if oversized:
                    data = data[:query["per_page"]]
                self._observe_page(data, slug)
            yield data
            if oversized:
                raise ValueError("Oversized GitHub page")
            links = response.links
            # HTTPX keys links by relation, silently replacing duplicate entries.
            if "link" in response.headers and (
                not links or links.keys() - {"first", "last", "prev", "next"}
                or response.headers["link"].count("<") != len(links)
                or len(re.findall(r";\s*rel\s*=", response.headers["link"], re.I)) != len(links)
            ):
                raise ValueError("Invalid pagination relations")
            current = int(query.get("page", 1))
            if (("prev" in links and linked_page(links["prev"]) != current - 1)
                    or ("first" in links and linked_page(links["first"]) != 1)):
                raise ValueError("Inconsistent prior page")
            if "last" in links:
                advertised = linked_page(links["last"])
                if advertised < current or (last is not None and advertised != last):
                    raise ValueError("Inconsistent last page")
                last = advertised
            link = links.get("next")
            if link is None:
                if last is not None and current != last:
                    raise ValueError("Missing next page")
                # A full page without a known end is ambiguous, even if a
                # previous-page link survived a truncated response.
                if last is None and isinstance(data, list) and len(data) == query["per_page"]:
                    query["page"] = current + 1
                    continue
                return
            # Reuse the original endpoint and filters, even for numeric repository links.
            page = linked_page(link)
            if page != current + 1 or (last is not None and page > last):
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
