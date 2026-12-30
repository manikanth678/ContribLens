"""Evidence schema validation and maintainer helpers for ClaimTrace."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
ASSOCIATIONS = MAINTAINER_ASSOCIATIONS | {
    "CONTRIBUTOR", "FIRST_TIMER", "FIRST_TIME_CONTRIBUTOR", "MANNEQUIN", "NONE",
}
_GITHUB_REPO = r"https://github\.com/([a-z0-9](?:[a-z0-9_-]{0,37}[a-z0-9])?/[a-z0-9_.-]{1,100})"
GITHUB_RECORD = re.compile(_GITHUB_REPO + r"/(issues|pull)/([1-9]\d{0,18})", re.I | re.ASCII)
DISCUSSION_URL = re.compile(_GITHUB_REPO + r"/discussions/([1-9]\d{0,18})", re.I | re.ASCII)
DISCOVERY_SOURCES = {"verified_links", "issue_body", "comments", "timeline_cross_references"}
PR_RELATIONSHIPS = ("verified_link", "cross_reference", "pr_url", "number_reference")

REQUIRED_TOP_LEVEL = (
    "issue",
    "comments",
    "pull_requests",
    "retrieval_status",
    "errors",
)

REQUIRED_ISSUE_KEYS = (
    "number",
    "title",
    "body",
    "state",
    "author",
    "created_at",
    "updated_at",
    "html_url",
    "assignees",
)

REQUIRED_COMMENT_KEYS = (
    "author",
    "author_association",
    "body",
    "created_at",
    "html_url",
)

REQUIRED_PR_KEYS = (
    "number",
    "title",
    "body",
    "state",
    "merged",
    "merged_at",
    "author",
    "linked_issue",
    "html_url",
)

VALID_STATES = {"open", "closed"}
VALID_RETRIEVAL_STATUS = {"complete", "partial", "failed"}


class SchemaError(ValueError):
    """Raised when evidence does not match the expected schema."""


def parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 timestamp into an aware UTC datetime."""
    if not isinstance(value, str):
        raise SchemaError(f"expected ISO-8601 string, got {type(value).__name__}")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            raise ValueError("missing time zone")
        return dt.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise SchemaError("invalid ISO-8601 timestamp or missing time zone") from exc


def is_maintainer(author_association: str) -> bool:
    """Return True if the association indicates a repository maintainer."""
    return author_association in MAINTAINER_ASSOCIATIONS


def _require_dict(obj: Any, where: str) -> dict:
    if not isinstance(obj, dict):
        raise SchemaError(f"{where} must be an object")
    for record in (obj, obj.get("repository")):
        if isinstance(record, dict) and (record.get("private") or record.get("visibility", "public") != "public"):
            raise SchemaError("non-public evidence")
    return obj


def _require_keys(obj: dict, keys: tuple[str, ...], where: str) -> None:
    for key in keys:
        if key not in obj:
            raise SchemaError(f"missing key {key!r} in {where}")


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_author(row: dict, where: str) -> None:
    association = row.get("author_association", "NONE")
    if (not _text(row["author"]) or not isinstance(association, str)
            or association not in ASSOCIATIONS):
        raise SchemaError(f"invalid author or association in {where}")


def _record_slug(row: dict, kind: str) -> str:
    url = row["html_url"]
    match = GITHUB_RECORD.fullmatch(url) if isinstance(url, str) else None
    if (type(row["number"]) is not int or not match or match[2].lower() != kind
            or str(row["number"]) != match[3] or match[1].split("/")[1] in (".", "..")):
        raise SchemaError(f"invalid GitHub {kind} URL or number")
    if not _text(row["title"]) or (row["body"] is not None and not isinstance(row["body"], str)):
        raise SchemaError(f"invalid {kind} title or body")
    return match[1].lower()


def _validate_reviews(reviews, pr_urls, timestamp):
    if not isinstance(reviews, list):
        raise SchemaError("invalid review collection")
    seen = set()
    for review in reviews:
        _require_dict(review, "review")
        _require_keys(review, ("author", "html_url", "pull_request", "state", "submitted_at"), "review")
        url = review["html_url"]
        if not isinstance(url, str) or url.lower() in seen:
            raise SchemaError("invalid or duplicate review URL")
        seen.add(url.lower())
        base, _, anchor = url.lower().partition("#pullrequestreview-")
        if (base not in pr_urls or not re.fullmatch("[1-9][0-9]*", anchor)
                or type(review["pull_request"]) is not int
                or str(review["pull_request"]) != base.rsplit("/", 1)[-1]
                or ("id" in review and (type(review["id"]) is not int or str(review["id"]) != anchor))
                or ("repository" in review and (not _text(review["repository"])
                    or review["repository"].lower() != pr_urls[base]))):
            raise SchemaError("invalid review attribution")
        if (not _text(review["author"]) or review["state"] not in (
                "APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED")):
            raise SchemaError("invalid submitted review")
        timestamp(review["submitted_at"])


def validate_evidence(evidence: Any, *, now: datetime | None = None) -> None:
    """Validate the evidence structure. Raises SchemaError on any problem."""
    if not isinstance(evidence, dict):
        raise SchemaError("evidence must be a JSON object")

    _require_dict(evidence, "evidence")
    _require_keys(evidence, REQUIRED_TOP_LEVEL, "evidence")

    # The capture time does not refresh old activity. It does bound the
    # events that could have been seen at collection (allow for clock skew).
    latest = now

    def timestamp(value):
        dt = parse_iso(value)
        if latest is not None and dt - latest > timedelta(minutes=5):
            raise SchemaError("timestamp is in the future")
        return dt

    if "fetched_at" in evidence:
        captured = timestamp(evidence["fetched_at"])
        # A fast collector clock cannot grant events a second skew allowance.
        latest = min(captured, now) if now is not None else captured

    # ---- issue ----
    issue = _require_dict(evidence["issue"], "'issue'")
    _require_keys(issue, REQUIRED_ISSUE_KEYS, "'issue'")
    if not isinstance(issue["state"], str) or issue["state"] not in VALID_STATES:
        raise SchemaError(f"issue.state must be one of {sorted(VALID_STATES)}")
    slug = _record_slug(issue, "issues")
    repo = evidence.get("repository")
    if isinstance(repo, dict):
        if ("owner" in repo or "name" in repo) and f"{repo.get('owner')}/{repo.get('name')}".lower() != slug:
            raise SchemaError("inconsistent repository owner or name")
        repo = repo.get("full_name")
    if "repository" in evidence and (not isinstance(repo, str) or slug != repo.lower()):
        raise SchemaError("inconsistent issue repository")
    scoped = "pr_discovery_scope" in evidence
    collected = scoped or "repository" in evidence
    if collected:
        _require_keys(issue, ("author_association", "labels"), "'issue'")
        _require_keys(evidence, ("fetched_at", "reviews"), "collection")
    if not scoped and "reviews" in evidence and "fetched_at" in evidence:
        # Only the compact export omits scope. It carries repository identity
        # and deliberately drops closure, edit and discovery metadata.
        if "repository" not in evidence or "closed_at" in issue or "verified_discussions" in evidence:
            raise SchemaError("missing PR discovery scope")
    _validate_author(issue, "issue")
    opened = timestamp(issue["created_at"])
    if opened > timestamp(issue["updated_at"]):
        raise SchemaError("inconsistent issue timestamps")
    if issue.get("closed_at") is not None:
        if timestamp(issue["closed_at"]) < opened or issue["state"] == "open":
            raise SchemaError("inconsistent issue closing timestamp")
    for key in ("assignees", "labels"):
        values = issue.get(key, [])
        if not isinstance(values, list) or not all(_text(value) for value in values):
            raise SchemaError(f"issue.{key} must be a list of nonempty strings")

    # ---- comments ----
    comments = evidence["comments"]
    if not isinstance(comments, list):
        raise SchemaError("'comments' must be a list")
    comment_urls = set()
    for i, comment in enumerate(comments):
        c = _require_dict(comment, f"comments[{i}]")
        _require_keys(c, REQUIRED_COMMENT_KEYS, f"comments[{i}]")
        if collected:
            _require_keys(c, ("id",), f"comments[{i}]")
            if not scoped and "updated_at" in c:
                raise SchemaError("missing PR discovery scope")
        _validate_author(c, f"comments[{i}]")
        if not isinstance(c["body"], str) or not isinstance(c["html_url"], str):
            raise SchemaError(f"invalid comments[{i}] body or URL")
        url = c["html_url"].lower()
        base, _, anchor = url.partition("#issuecomment-")
        if (base != issue["html_url"].lower() or not re.fullmatch("[1-9][0-9]*", anchor)
                or ("id" in c and (type(c["id"]) is not int or str(c["id"]) != anchor))
                or url in comment_urls):
            raise SchemaError(f"invalid or duplicate comments[{i}] URL")
        comment_urls.add(url)
        created = timestamp(c["created_at"])
        if created < opened or ((scoped or c.get("updated_at") is not None)
                                and timestamp(c.get("updated_at")) < created):
            raise SchemaError(f"inconsistent comments[{i}] timestamps")

    # ---- pull_requests ----
    prs = evidence["pull_requests"]
    if not isinstance(prs, list):
        raise SchemaError("'pull_requests' must be a list")
    pr_urls = {}
    for i, pr in enumerate(prs):
        p = _require_dict(pr, f"pull_requests[{i}]")
        _require_keys(p, REQUIRED_PR_KEYS, f"pull_requests[{i}]")
        if scoped:
            _require_keys(p, ("repository", "relationship", "sources", "draft"), f"pull_requests[{i}]")
        elif collected and ("relationship" in p or "sources" in p):
            raise SchemaError("missing PR discovery scope")
        if not isinstance(p["state"], str) or p["state"] not in VALID_STATES:
            raise SchemaError(
                f"pull_requests[{i}].state must be one of {sorted(VALID_STATES)}"
            )
        if p["linked_issue"] is not None and (type(p["linked_issue"]) is not int or p["linked_issue"] <= 0):
            raise SchemaError(
                f"pull_requests[{i}].linked_issue must be int or null"
            )
        pr_slug = _record_slug(p, "pull")
        _validate_author(p, f"pull_requests[{i}]")
        if ("repository" in p and (not isinstance(p["repository"], str)
                                   or p["repository"].lower() != pr_slug)):
            raise SchemaError(f"inconsistent pull_requests[{i}] repository")
        if p["html_url"].lower() in pr_urls or (pr_slug == slug and p["number"] == issue["number"]):
            raise SchemaError("duplicate or conflicting pull request")
        pr_urls[p["html_url"].lower()] = pr_slug
        if (type(p["merged"]) is not bool or p["merged"] != (p["merged_at"] is not None)
                or (p["merged"] and p["state"] != "closed")):
            raise SchemaError(f"inconsistent pull_requests[{i}] merge state")
        verified = p["linked_issue"] == issue["number"]
        if "relationship" in p and (p["relationship"] not in PR_RELATIONSHIPS
                or (p["relationship"] == "verified_link") != verified):
            raise SchemaError(f"inconsistent pull_requests[{i}] link")
        if "sources" in p and (not isinstance(p["sources"], list) or not p["sources"]
                or not all(_text(source) for source in p["sources"])
                or ("verified_links" in p["sources"]) != verified):
            raise SchemaError(f"inconsistent pull_requests[{i}] sources")
        if "draft" in p and type(p["draft"]) is not bool:
            raise SchemaError(f"invalid pull_requests[{i}] draft state")
        dates = {field: timestamp(p[field]) for field in ("created_at", "updated_at", "merged_at", "closed_at")
                 if p.get(field) is not None}
        if ((collected and not {"created_at", "updated_at"} <= dates.keys())
                or ("closed_at" in dates and p["state"] == "open")
                or ("created_at" in dates and min(dates.values()) < dates["created_at"])):
            raise SchemaError(f"inconsistent pull_requests[{i}] timestamps")

    discussions = evidence.get("verified_discussions", [])
    if not isinstance(discussions, list):
        raise SchemaError("invalid discussion collection")
    identities = {(slug, str(issue["number"]))}
    identities.update((repo, url.rsplit("/", 1)[-1]) for url, repo in pr_urls.items())
    for url in discussions:
        match = DISCUSSION_URL.fullmatch(url) if isinstance(url, str) else None
        if not match or match[1].split("/")[1] in (".", "..") or (match[1].lower(), match[2]) in identities:
            raise SchemaError("invalid or conflicting discussion URL")
        identities.add((match[1].lower(), match[2]))

    # ---- retrieval_status ----
    status = evidence["retrieval_status"]
    if not isinstance(status, str) or status not in VALID_RETRIEVAL_STATUS:
        raise SchemaError(
            f"retrieval_status must be one of {sorted(VALID_RETRIEVAL_STATUS)}"
        )

    # ---- errors ----
    if not isinstance(evidence["errors"], list):
        raise SchemaError("'errors' must be a list")
    if status == "complete":
        if evidence["errors"]:
            raise SchemaError("complete evidence contains retrieval errors")
        scope = evidence.get("pr_discovery_scope")
        if scoped and (
            not isinstance(scope, list) or len(scope) != len(DISCOVERY_SOURCES)
            or not all(source in scope for source in DISCOVERY_SOURCES)
            or not isinstance(evidence.get("reviews"), list)
        ):
            raise SchemaError("incomplete PR discovery or reviews")
        if "reviews" in evidence:
            _validate_reviews(evidence["reviews"], pr_urls, timestamp)
