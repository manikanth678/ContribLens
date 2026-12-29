"""Bridge the detailed GitHub collector to the investigation CLI."""

from contextlib import closing

from backend.contract import to_classifier_evidence
from backend.evidence import collect_evidence
from backend.github_client import GitHubClient
from backend.inputs import parse_issue


def _restore_provenance(raw: dict, evidence: dict) -> None:
    # Projection can reject individual records. Never pair rows by position or
    # PR number alone, since different repositories can have the same number.
    for collection, fields in (
        ("pull_requests", ("repository", "relationship", "sources", "draft")),
        ("reviews", ("repository",)),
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


def retrieve_evidence(slug: str, number: int) -> dict:
    """Return classifier evidence, retaining partial results and source errors."""
    target = parse_issue(slug, number)
    with closing(GitHubClient()) as client:
        raw = collect_evidence(client, *target)

    evidence = to_classifier_evidence(raw)
    evidence["pr_discovery_scope"] = raw.get("pr_discovery_scope")
    _restore_provenance(raw, evidence)

    issue = evidence["issue"]
    if issue is None or raw.get("retrieval_status") == "failed":
        # There is no honest issue object for a 404. The CLI guard handles
        # failed envelopes before making any availability recommendation.
        evidence["retrieval_status"] = "failed"
        return evidence

    if "closed_at" in raw["issue"]:
        issue["closed_at"] = raw["issue"]["closed_at"]

    # GitHub uses null for empty issue/PR descriptions. A missing author
    # or association, however, cannot be inferred from the surrounding text.
    for collection, records in (
        ("issue", [issue]),
        ("comments", evidence["comments"]),
        ("pull_requests", evidence["pull_requests"]),
    ):
        for index, record in enumerate(records):
            if record["body"] is None:
                record["body"] = ""
            missing_role = collection == "comments" and not record["author_association"]
            if not record["author"] or missing_role:
                evidence["errors"].append({
                    "source": "issue" if collection == "issue" else f"{collection}[{index}]",
                    "error": "MissingAuthorMetadata",
                })

    if evidence["errors"]:
        evidence["retrieval_status"] = "partial"
    return evidence
