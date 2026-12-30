"""Project detailed evidence onto Person B's JSON schema and guard classification."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError

from backend.evidence import DISCOVERY_SOURCES, collect_evidence
from backend.github_client import GitHubClient


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class _Repository(_Record):
    owner: str
    name: str
    full_name: str


class _Issue(_Record):
    number: PositiveInt
    title: str
    body: str | None
    state: Literal["open", "closed"]
    author: str | None
    author_association: str | None
    labels: list[str]
    assignees: list[str]
    created_at: str
    updated_at: str
    html_url: str


class _Comment(_Record):
    id: PositiveInt
    author: str | None
    author_association: str | None
    body: str
    created_at: str
    html_url: str


class _PullRequest(_Record):
    number: PositiveInt
    title: str
    body: str | None
    state: Literal["open", "closed"]
    merged: bool
    merged_at: str | None
    author: str | None
    linked_issue: PositiveInt | None
    created_at: str
    updated_at: str
    html_url: str


class _Review(_Record):
    pull_request: PositiveInt
    author: str | None
    state: str
    submitted_at: str | None
    html_url: str


class _CompleteEvidence(_Record):
    repository: _Repository
    issue: _Issue
    comments: list[_Comment]
    pull_requests: list[_PullRequest]
    reviews: list[_Review]
    fetched_at: str
    retrieval_status: Literal["complete"]
    errors: list = Field(max_length=0)


class IncompleteEvidenceError(ValueError):
    """The classifier must abstain until retrieval succeeds."""


def _utc(value):
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError("Missing time zone")
    return timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z")


def classify_if_complete(evidence, classifier):
    """Require classifier-format evidence, including a successful retrieval."""
    try:
        verified = _CompleteEvidence.model_validate(evidence)
        _utc(verified.fetched_at)
    except (ValueError, OverflowError):
        raise IncompleteEvidenceError("Incomplete or invalid evidence") from None
    return classifier(evidence)


def to_classifier_evidence(raw):
    owner, repo = raw["repository"].split("/", 1)
    errors = list(raw["errors"]) if isinstance(raw.get("errors"), list) else [
        {"source": "errors", "error": "MissingErrorList"}
    ]

    def project(model, row, source, **extra):
        try:
            values = {**row, "html_url": row["url"], **extra}
            fields = {key: values[key] for key in model.model_fields}
            return model.model_validate(fields).model_dump()
        except (KeyError, TypeError, ValidationError):
            errors.append({"source": source, "error": "InvalidRecord"})
            return None

    issue = None
    raw_issue = raw.get("issue")
    # Older saved evidence predates collection of the reporter's association.
    if isinstance(raw_issue, dict) and "author_association" not in raw_issue:
        raw_issue = {**raw_issue, "author_association": None}
        errors.append({"source": "issue.author_association", "error": "MissingField"})
    if raw_issue is not None or not errors:
        issue = project(_Issue, raw_issue, "issue")

    scope = raw.get("pr_discovery_scope")
    if issue:
        if not isinstance(raw.get("timeline"), list):
            errors.append({"source": "timeline", "error": "MissingCollection"})
        if isinstance(scope, list) and len(scope) > len(DISCOVERY_SOURCES):
            errors.append({"source": "pr_discovery_scope", "error": "InvalidDiscoveryScope"})
        for source in DISCOVERY_SOURCES:
            if isinstance(scope, list) and source in scope:
                continue
            prefix = "timeline" if source == "timeline_cross_references" else source
            if not any(isinstance(e, dict) and str(e.get("source")).startswith(prefix)
                       for e in errors):
                errors.append({"source": source, "error": "MissingDiscoveryCoverage"})

    def records(source, model):
        rows = raw.get(source)
        if not isinstance(rows, list):
            errors.append({"source": source, "error": "MissingCollection"})
            return []
        result = []
        for index, row in enumerate(rows):
            extra = {}
            if isinstance(row, dict):
                if model is _PullRequest:
                    linked = issue and row.get("relationship") == "verified_link"
                    extra["linked_issue"] = issue["number"] if linked else None
                elif model is _Review:
                    extra["pull_request"] = row.get("pr_number")
            record = project(model, row, f"{source}[{index}]", **extra)
            if record is not None:
                result.append(record)
        return result

    comments = records("comments", _Comment)
    pull_requests = records("pull_requests", _PullRequest)
    reviews = records("reviews", _Review)
    try:
        fetched_at = _utc(raw.get("fetched_at"))
    except (ValueError, TypeError, OverflowError):
        errors.append({"source": "fetched_at", "error": "InvalidTimestamp"})
        fetched_at = _utc(datetime.now(UTC).isoformat())

    if raw.get("retrieval_status") != "complete" and not errors:
        errors.append({"source": "retrieval_status", "error": "IncompleteRetrieval"})

    status = "partial" if errors else "complete"
    if issue is None or raw.get("retrieval_status") == "failed":
        status = "failed"
    return {
        "repository": {"owner": owner, "name": repo, "full_name": f"{owner}/{repo}"},
        "issue": issue,
        "comments": comments,
        "pull_requests": pull_requests,
        "reviews": reviews,
        "fetched_at": fetched_at,
        "retrieval_status": status,
        "errors": errors,
    }


def write_evidence(evidence, output):
    """Replace atomically so a concurrent reader never sees a truncated file."""
    path = Path(output)
    stream = NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
    )
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(evidence, stream, indent=2, allow_nan=False)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("owner")
    parser.add_argument("repo")
    parser.add_argument("issue_number", type=int)
    parser.add_argument("--output", default="evidence_for_b.json")
    args = parser.parse_args(argv)
    client = GitHubClient()
    try:
        raw = collect_evidence(client, args.owner, args.repo, args.issue_number)
        evidence = to_classifier_evidence(raw)
        write_evidence(evidence, args.output)
        print(f"Saved: {args.output}")
        print(f"Status: {evidence['retrieval_status']}")
        return 0 if evidence["retrieval_status"] == "complete" else 1
    except (OSError, ValueError):
        parser.error("Invalid input or unable to write evidence")
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
