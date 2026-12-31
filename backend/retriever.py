"""Bridge the detailed GitHub collector to the investigation CLI and API."""

from contextlib import closing, nullcontext

from backend.contract import to_classifier_evidence
from backend.evidence import collect_evidence
from backend.github_client import GitHubClient
from backend.inputs import parse_issue


def _restore_provenance(raw: dict, evidence: dict) -> None:
    # Projection can reject individual records. Never pair rows by position or
    # PR number alone, since different repositories can have the same number.
    for collection, fields in (
        ("pull_requests", ("repository", "relationship", "sources", "draft",
                           "author_association", "closed_at")),
        ("reviews", ("repository", "author_association", "id")),
        ("comments", ("updated_at",)),
    ):
        rows = raw.get(collection)
        if not isinstance(rows, list):
            continue  # The projection already recorded a missing collection.
        originals = {
            row["url"]: row for row in rows
            if isinstance(row, dict) and isinstance(row.get("url"), str)
        }
        for record in evidence[collection]:
            source = originals[record["html_url"]]
            record.update({key: source[key] for key in fields if key in source})


def retrieve_evidence(slug: str, number: int, *, client: GitHubClient | None = None) -> dict:
    """Return classifier evidence. A caller supplying a client owns its lifetime."""
    target = parse_issue(slug, number)
    with closing(GitHubClient()) if client is None else nullcontext(client) as source:
        raw = collect_evidence(source, *target)

    evidence = to_classifier_evidence(raw)
    evidence["pr_discovery_scope"] = raw.get("pr_discovery_scope")
    if raw.get("verified_discussions"):
        evidence["verified_discussions"] = raw["verified_discussions"]
    _restore_provenance(raw, evidence)

    issue = evidence["issue"]
    if issue is None or raw.get("retrieval_status") == "failed":
        # There is no honest issue object for a 404. The CLI guard handles
        # failed envelopes before making any availability recommendation.
        evidence["retrieval_status"] = "failed"
        return evidence

    if "closed_at" in raw["issue"]:
        issue["closed_at"] = raw["issue"]["closed_at"]

    # GitHub uses null for empty issue/PR descriptions.
    for record in [issue, *evidence["pull_requests"]]:
        if record["body"] is None:
            record["body"] = ""
    return evidence
