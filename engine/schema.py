"""Evidence schema validation and maintainer helpers for ClaimTrace."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}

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
    except ValueError as exc:
        raise SchemaError(f"invalid ISO-8601 timestamp: {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_maintainer(author_association: str) -> bool:
    """Return True if the association indicates a repository maintainer."""
    return author_association in MAINTAINER_ASSOCIATIONS


def _require_dict(obj: Any, where: str) -> dict:
    if not isinstance(obj, dict):
        raise SchemaError(f"{where} must be an object")
    return obj


def _require_keys(obj: dict, keys: tuple[str, ...], where: str) -> None:
    for key in keys:
        if key not in obj:
            raise SchemaError(f"missing key {key!r} in {where}")


def validate_evidence(evidence: Any) -> None:
    """Validate the evidence structure. Raises SchemaError on any problem."""
    if not isinstance(evidence, dict):
        raise SchemaError("evidence must be a JSON object")

    _require_keys(evidence, REQUIRED_TOP_LEVEL, "evidence")

    # ---- issue ----
    issue = _require_dict(evidence["issue"], "'issue'")
    _require_keys(issue, REQUIRED_ISSUE_KEYS, "'issue'")
    if issue["state"] not in VALID_STATES:
        raise SchemaError(f"issue.state must be one of {sorted(VALID_STATES)}")
    parse_iso(issue["created_at"])
    parse_iso(issue["updated_at"])
    if issue.get("closed_at") is not None:
        parse_iso(issue["closed_at"])
    if not isinstance(issue["assignees"], list):
        raise SchemaError("issue.assignees must be a list")

    # ---- comments ----
    comments = evidence["comments"]
    if not isinstance(comments, list):
        raise SchemaError("'comments' must be a list")
    for i, comment in enumerate(comments):
        c = _require_dict(comment, f"comments[{i}]")
        _require_keys(c, REQUIRED_COMMENT_KEYS, f"comments[{i}]")
        parse_iso(c["created_at"])

    # ---- pull_requests ----
    prs = evidence["pull_requests"]
    if not isinstance(prs, list):
        raise SchemaError("'pull_requests' must be a list")
    for i, pr in enumerate(prs):
        p = _require_dict(pr, f"pull_requests[{i}]")
        _require_keys(p, REQUIRED_PR_KEYS, f"pull_requests[{i}]")
        if p["state"] not in VALID_STATES:
            raise SchemaError(
                f"pull_requests[{i}].state must be one of {sorted(VALID_STATES)}"
            )
        if p["merged_at"] is not None:
            parse_iso(p["merged_at"])
        if p["linked_issue"] is not None and not isinstance(p["linked_issue"], int):
            raise SchemaError(
                f"pull_requests[{i}].linked_issue must be int or null"
            )

    # ---- retrieval_status ----
    status = evidence["retrieval_status"]
    if status not in VALID_RETRIEVAL_STATUS:
        raise SchemaError(
            f"retrieval_status must be one of {sorted(VALID_RETRIEVAL_STATUS)}"
        )

    # ---- errors ----
    if not isinstance(evidence["errors"], list):
        raise SchemaError("'errors' must be a list")
