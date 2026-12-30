"""Bounded PR discovery. Only GitHub's link connection establishes linked_issue."""

import re

import httpx

from backend.github_client import (
    GitHubRateLimitError, PublicRepositoryError, check_public_record, collect_pages, collect_records, fetch_error,
)
from backend.inputs import parse_issue, verify_source_url

MAX_CANDIDATES = 20
FETCH_ERRORS = (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, AttributeError)

_LINKS = """
query IssueLinks($owner: String!, $repo: String!, $number: Int!, $limit: Int!) {
  repository(owner: $owner, name: $repo) {
    visibility
    issue(number: $number) {
      url
      closedByPullRequestsReferences(first: $limit, includeClosedPrs: true) {
        totalCount
        pageInfo { hasNextPage }
        nodes { number repository { nameWithOwner visibility } }
      }
    }
  }
}
"""

_DISCUSSION = """
query DiscussionReference($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    visibility
    nameWithOwner
    discussion(number: $number) { number url }
  }
}
"""

_API_PR = re.compile(r"https://api\.github\.com/repos/([^/]+/[^/]+)/pulls/([0-9]+)")
_TEXT_REFERENCE = re.compile(
    r"(?<![\w/.-])(?:"
    r"https://github\.com/([\w-]{1,39}/[\w.-]{1,100})/pull/|"
    r"(?:([\w-]{1,39}/[\w.-]{1,100}))?#"
    r")([1-9][0-9]{0,18})(?![\w-])", re.I | re.ASCII
)


def verified_links(client, owner, repo, number, errors):
    payload = client.graphql(_LINKS, {
        "owner": owner, "repo": repo, "number": number, "limit": MAX_CANDIDATES
    })
    if payload.get("errors", []) != []:
        if errors is None:
            raise ValueError("Incomplete GitHub link query")
        errors.append({"source": "verified_links", "error": "GraphQLError"})
        if not payload.get("data"):
            return
    repository = payload["data"]["repository"]
    if repository["visibility"] != "PUBLIC":
        raise PublicRepositoryError("Expected a public repository")
    issue = repository["issue"]
    verify_source_url(issue["url"], f"https://github.com/{owner}/{repo}/issues/{number}")
    links = issue["closedByPullRequestsReferences"]
    page_info = links.get("pageInfo")
    more = page_info.get("hasNextPage") if isinstance(page_info, dict) else None
    if not isinstance(links["nodes"], list):
        raise ValueError("Invalid verified link connection")
    total = links.get("totalCount")
    if more is not False or type(total) is not int or total != len(links["nodes"]):
        if errors is None:
            raise ValueError("Incomplete GitHub link connection")
        errors.append({"source": "verified_links",
                       "error": "LinkLimitExceeded" if more is True else "InvalidPageInfo"})

    def parse(node):
        if node["repository"]["visibility"] == "PUBLIC":
            if type(node["number"]) is not int:
                raise ValueError("Invalid linked pull request number")
            return parse_issue(node["repository"]["nameWithOwner"], node["number"])
        elif errors is not None:
            # Never publish a restricted repository's name or PR number.
            errors.append({"source": "verified_links", "error": "UnavailableLinkedPR"})
        else:
            raise ValueError("Cannot inspect a non-public linked PR")

    seen = set()
    for ref in collect_records(links["nodes"], "verified_links", errors, parse):
        key = (ref[0].lower(), ref[1].lower(), ref[2])
        if key in seen:
            if errors is None:
                raise ValueError("Duplicate verified link")
            errors.append({"source": "verified_links", "error": "DuplicateLink"})
            continue
        seen.add(key)
        yield ref


def timeline_reference(event):
    if not isinstance(event["event"], str) or not re.fullmatch("[a-z0-9_-]+", event["event"]):
        raise ValueError("Invalid timeline event")
    if event["event"] != "cross-referenced":
        return None
    issue = event["source"]["issue"]
    if "pull_request" not in issue:
        if type(issue.get("number")) is not int or issue["number"] <= 0:
            raise ValueError("Invalid timeline issue")
        owner, repo, number = parse_issue(issue["html_url"])
        check_public_record(issue, f"{owner}/{repo}")
        if number != issue["number"]:
            raise ValueError("Conflicting timeline issue identity")
        return None
    match = _API_PR.fullmatch(issue["pull_request"]["url"])
    if not match:
        raise ValueError("Unexpected pull request API URL")
    owner, repo, number = parse_issue(*match.groups())
    slug = f"{owner}/{repo}"
    check_public_record(issue, slug)
    if "number" in issue and (type(issue["number"]) is not int or issue["number"] != number):
        raise ValueError("Conflicting timeline source number")
    if "html_url" in issue:
        verify_source_url(issue["html_url"], f"https://github.com/{slug}/pull/{number}")
    return owner, repo, number


def get_pull_request(client, owner, repo, pr_number):
    owner, repo, pr_number = parse_issue(f"{owner}/{repo}", pr_number)
    pr = client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
    base = pr["base"]["repo"]
    check_public_record(base)
    if (type(pr["number"]) is not int or pr["number"] != pr_number or
            base["full_name"].lower() != f"{owner}/{repo}".lower()):
        raise ValueError("Unexpected pull request")

    return {
        "number": pr["number"],
        "repository": pr["base"]["repo"]["full_name"],
        "title": pr["title"],
        "body": pr["body"],
        "state": pr["state"],
        "merged": pr["merged"],
        "draft": pr.get("draft"),
        "author": (pr.get("user") or {}).get("login"),
        "author_association": pr.get("author_association"),
        "url": verify_source_url(pr["html_url"], f"https://github.com/{owner}/{repo}/pull/{pr_number}"),
        "created_at": pr["created_at"],
        "updated_at": pr["updated_at"],
        "closed_at": pr.get("closed_at"),
        "merged_at": pr["merged_at"]
    }


def _verified_discussion(client, owner, repo, number):
    """Resolve an ambiguous #N only with affirmative, public GitHub evidence."""
    payload = client.graphql(_DISCUSSION, {"owner": owner, "repo": repo, "number": number})
    repository = (payload.get("data") or {}).get("repository")
    slug = f"{owner}/{repo}"
    if not repository:
        return None
    if repository.get("visibility") in ("PRIVATE", "INTERNAL"):
        raise PublicRepositoryError("Restricted discussion repository")
    if (payload.get("errors", []) != [] or repository["visibility"] != "PUBLIC"
            or repository["nameWithOwner"].lower() != slug.lower()):
        return None
    discussion = repository.get("discussion")
    if (not discussion or type(discussion["number"]) is not int
            or discussion["number"] != number):
        return None
    return verify_source_url(discussion["url"], f"https://github.com/{slug}/discussions/{number}")


def _number_is_pr(client, ref, verified_discussions, record, *, same_repository):
    """Resolve shorthand. An inconclusive lookup always preserves the failure."""
    owner, repo, number = ref
    path = f"/repos/{owner}/{repo}/issues/{number}"
    try:
        issue = client.get(path)
    except httpx.HTTPStatusError as error:
        # Only an issue-endpoint 404 on an ambiguous number is eligible.
        # A missing repository, root issue or known PR must remain a failure.
        if (isinstance(error, GitHubRateLimitError) or error.response.status_code != 404
                or error.request.method != "GET" or error.request.url != f"https://api.github.com{path}"
                or getattr(client, "authenticated", False) is not True):
            raise
        try:
            url = _verified_discussion(client, owner, repo, number)
        except FETCH_ERRORS as lookup_error:
            if same_repository and isinstance(lookup_error, PublicRepositoryError):
                raise
            record("discussion", lookup_error)
            url = None
        if not url:
            raise
        if verified_discussions is not None:
            verified_discussions.append(url)
        return False
    if type(issue["number"]) is not int or issue["number"] != number:
        raise ValueError("Unexpected issue")
    if "pull_request" in issue:
        return True
    verify_source_url(issue["html_url"], f"https://github.com/{owner}/{repo}/issues/{number}")
    return False


def find_referenced_prs(client, timeline, *, target=None, body=None, comments=(), errors=None,
                        verified_discussions=None):
    """Keep the original two-argument interface, raising on errors without a sink."""
    candidates = {}
    truncated = False

    def record(source, error):
        if errors is None:
            raise error
        errors.append(fetch_error(source, error))

    def add(ref, source, relationship):
        nonlocal truncated
        owner, repo, number = ref
        key = (owner.lower(), repo.lower(), number)
        if key not in candidates and len(candidates) >= MAX_CANDIDATES:
            truncated = True
            return
        candidate = candidates.setdefault(key, {
            "ref": ref, "sources": set(), "relationship": relationship
        })
        candidate["sources"].add(source)
        if candidate["relationship"] == "number_reference":
            candidate["relationship"] = relationship

    if target and getattr(client, "authenticated", False) is True:
        try:
            for ref in verified_links(client, *target, errors):
                add(ref, "verified_links", "verified_link")
        except PublicRepositoryError:
            raise
        except FETCH_ERRORS as error:
            record("verified_links", error)

    for event in timeline:
        try:
            ref = timeline_reference(event)
            if ref:
                add(ref, "timeline", "cross_reference")
        except FETCH_ERRORS as error:
            record("timeline_reference", error)

    if target:
        owner, repo, number = target
        texts = [("issue_body", body)]
        texts.extend((f"comment:{c['id']}", c["body"]) for c in comments)
        for source, text in texts:
            if text is not None and not isinstance(text, str):
                record(source, ValueError("Invalid GitHub text"))
                continue
            for match in _TEXT_REFERENCE.finditer(text or ""):
                url_repo, short_repo, num = match.groups()
                try:
                    ref = parse_issue(url_repo or short_repo or f"{owner}/{repo}", num)
                except ValueError:
                    continue
                if (ref[0].lower(), ref[1].lower(), ref[2]) != (owner.lower(), repo.lower(), number):
                    add(ref, source, "pr_url" if url_repo else "number_reference")
                if truncated:
                    break
            if truncated:
                break

    if truncated:
        if errors is None:
            raise ValueError("Too many references")
        errors.append({"source": "pull_requests", "error": "CandidateLimitExceeded"})

    pull_requests = []
    for candidate in candidates.values():
        owner, repo, number = candidate["ref"]
        same_repository = target is not None and (
            owner.lower(), repo.lower()) == (target[0].lower(), target[1].lower())
        try:
            if (candidate["relationship"] == "number_reference"
                    and not _number_is_pr(client, candidate["ref"], verified_discussions, record,
                                          same_repository=same_repository)):
                continue
            pr = get_pull_request(client, owner, repo, number)
            pr["relationship"] = candidate["relationship"]
            pr["sources"] = sorted(candidate["sources"])
            pull_requests.append(pr)
        except FETCH_ERRORS as error:
            if same_repository and isinstance(error, PublicRepositoryError):
                raise
            # A timeline-only reference may name a private repo visible to a token.
            record("pull_request:" + ",".join(sorted(candidate["sources"])), error)
    return pull_requests


def get_pr_reviews(client, owner, repo, pr_number, *, errors=None):
    owner, repo, pr_number = parse_issue(f"{owner}/{repo}", pr_number)
    data = collect_pages(
        client, f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
        f"reviews:{owner}/{repo}#{pr_number}", errors
    )

    seen = set()

    def parse(review):
        if review["state"] == "PENDING":
            return None
        check_public_record(review, f"{owner}/{repo}")
        rid = review["id"]
        if type(rid) is not int or rid <= 0 or rid in seen:
            raise ValueError("Invalid review ID")
        seen.add(rid)
        url = f"https://github.com/{owner}/{repo}/pull/{pr_number}#pullrequestreview-{rid}"
        return {
            "id": rid,
            "author": (review.get("user") or {}).get("login"),
            "state": review["state"],
            "body": review["body"],
            "url": verify_source_url(review["html_url"], url),
            "submitted_at": review.get("submitted_at"),
            "author_association": review.get("author_association")
        }

    return collect_records(data, f"reviews:{owner}/{repo}#{pr_number}", errors, parse)
