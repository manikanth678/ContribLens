"""Bounded PR discovery. Only GitHub's link connection establishes linked_issue."""

import re

import httpx

from backend.github_client import collect_pages, fetch_error
from backend.inputs import parse_issue

MAX_CANDIDATES = 20
FETCH_ERRORS = (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, AttributeError)

_LINKS = """
query IssueLinks($owner: String!, $repo: String!, $number: Int!, $limit: Int!) {
  repository(owner: $owner, name: $repo) {
    visibility
    issue(number: $number) {
      closedByPullRequestsReferences(first: $limit, includeClosedPrs: true) {
        pageInfo { hasNextPage }
        nodes { number repository { nameWithOwner visibility } }
      }
    }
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
    if payload.get("errors"):
        if errors is None:
            raise ValueError("Incomplete GitHub link query")
        errors.append({"source": "verified_links", "error": "GraphQLError"})
        if not payload.get("data"):
            return
    repository = payload["data"]["repository"]
    if repository["visibility"] != "PUBLIC":
        raise ValueError("Expected a public repository")
    links = repository["issue"]["closedByPullRequestsReferences"]
    more = links["pageInfo"]["hasNextPage"]
    if type(more) is not bool or not isinstance(links["nodes"], list):
        raise ValueError("Invalid verified link connection")
    if more:
        if errors is None:
            raise ValueError("GitHub link limit exceeded")
        errors.append({"source": "verified_links", "error": "LinkLimitExceeded"})
    for node in links["nodes"]:
        if node["repository"]["visibility"] == "PUBLIC":
            yield parse_issue(node["repository"]["nameWithOwner"], node["number"])
        elif errors is not None:
            # Never publish a restricted repository's name or PR number.
            errors.append({"source": "verified_links", "error": "UnavailableLinkedPR"})
        else:
            raise ValueError("Cannot inspect a non-public linked PR")


def timeline_reference(event):
    if event["event"] != "cross-referenced":
        return None
    issue = event["source"]["issue"]
    if (issue.get("repository") or {}).get("private"):
        return None
    if "pull_request" not in issue:
        return None
    match = _API_PR.fullmatch(issue["pull_request"]["url"])
    if not match:
        raise ValueError("Unexpected pull request API URL")
    return parse_issue(*match.groups())


def get_pull_request(client, owner, repo, pr_number):
    owner, repo, pr_number = parse_issue(f"{owner}/{repo}", pr_number)
    pr = client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
    if (pr["number"] != pr_number or
            pr["base"]["repo"]["full_name"].lower() != f"{owner}/{repo}".lower() or
            pr["base"]["repo"].get("private")):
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
        "url": pr["html_url"],
        "created_at": pr["created_at"],
        "updated_at": pr["updated_at"],
        "closed_at": pr.get("closed_at"),
        "merged_at": pr["merged_at"]
    }


def find_referenced_prs(client, timeline, *, target=None, body=None, comments=(), errors=None):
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
        try:
            if candidate["relationship"] == "number_reference":
                issue = client.get(f"/repos/{owner}/{repo}/issues/{number}")
                if issue["number"] != number:
                    raise ValueError("Unexpected issue")
                if "pull_request" not in issue:
                    continue
            pr = get_pull_request(client, owner, repo, number)
            pr["relationship"] = candidate["relationship"]
            pr["sources"] = sorted(candidate["sources"])
            pull_requests.append(pr)
        except FETCH_ERRORS as error:
            # A timeline-only reference may name a private repo visible to a token.
            record("pull_request:" + ",".join(sorted(candidate["sources"])), error)
    return pull_requests


def get_pr_reviews(client, owner, repo, pr_number, *, errors=None):
    owner, repo, pr_number = parse_issue(f"{owner}/{repo}", pr_number)
    data = collect_pages(
        client, f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
        f"reviews:{owner}/{repo}#{pr_number}", errors
    )

    return [
        {
            "id": review["id"],
            "author": (review.get("user") or {}).get("login"),
            "state": review["state"],
            "body": review["body"],
            "url": review["html_url"],
            "submitted_at": review.get("submitted_at"),
            "author_association": review.get("author_association")
        }
        for review in data if review["state"] != "PENDING"
    ]
