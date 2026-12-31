import argparse
import json
from datetime import datetime, timezone

from backend.github_client import GitHubClient, PublicRepositoryError, fetch_error
from backend.inputs import parse_issue
from backend.issues import get_issue
from backend.comments import get_issue_comments
from backend.timeline import get_issue_timeline
from backend.pull_requests import FETCH_ERRORS, find_referenced_prs, get_pr_reviews

DISCOVERY_SOURCES = ("timeline_cross_references", "issue_body", "comments", "verified_links")


def _timestamp(value):
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except (TypeError, ValueError, OverflowError):
        return False


def _check_record(record, kind, source, errors):
    """Keep usable fields while withholding completeness on bad metadata."""
    def text(value):
        return isinstance(value, str) and bool(value.strip())

    if not text(record["author"]) or (kind in ("issue", "comments") and not text(record["author_association"])):
        errors.append({"source": source, "error": "MissingAuthorMetadata"})

    if kind == "reviews":
        valid = (record["state"] in ("APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED")
                 and _timestamp(record["submitted_at"]))
    else:
        valid = _timestamp(record["created_at"])
        if kind == "comments":
            valid = valid and _timestamp(record["updated_at"])
        if kind != "comments":
            valid = (valid and _timestamp(record["updated_at"]) and text(record["title"])
                     and record["state"] in ("open", "closed")
                     and (record["closed_at"] is None or _timestamp(record["closed_at"])))
        if kind == "issue":
            valid = valid and all(text(user) for user in record["assignees"])
        if kind == "pull_requests":
            valid = (valid and type(record["draft"]) is bool and type(record["merged"]) is bool
                      and (record["merged_at"] is None or _timestamp(record["merged_at"]))
                      and record["merged"] == (record["merged_at"] is not None)
                      and (not record["merged"] or record["state"] == "closed"))
        if valid:
            created = datetime.fromisoformat(record["created_at"])
            valid = (created <= datetime.fromisoformat(record["updated_at"])
                     and not (record.get("closed_at") and record.get("state") == "open"))
    if not valid:
        errors.append({"source": source, "error": "InvalidRecord"})


def collect_evidence(client, owner, repo, issue_number):
    owner, repo, issue_number = parse_issue(f"{owner}/{repo}", issue_number)
    if isinstance(client, GitHubClient):
        client.begin_investigation()
    evidence = {
        "repository": f"{owner}/{repo}",
        "issue": None,
        "comments": [],
        "timeline": [],
        "pull_requests": [],
        "verified_discussions": [],
        "reviews": [],
        "fetched_at": None,
        "retrieval_status": "complete",
        "pr_discovery_scope": [],
        "errors": []
    }

    def fetch(source, function, default):
        try:
            return function()
        except FETCH_ERRORS as error:
            evidence["errors"].append(fetch_error(source, error))
            return default

    target = (owner, repo, issue_number)
    issue = evidence["issue"] = fetch("issue", lambda: get_issue(client, *target), None)
    if issue is not None:
        _check_record(issue, "issue", "issue", evidence["errors"])
        evidence["comments"] = fetch(
            "comments", lambda: get_issue_comments(client, *target, errors=evidence["errors"]), []
        )
        # A missing Link header or a shifting page boundary can hide comments.
        expected = issue.get("comment_count")
        for index, comment in enumerate(evidence["comments"]):
            _check_record(comment, "comments", f"comments[{index}]", evidence["errors"])
        seen_ids = {c["id"] for c in evidence["comments"] if type(c["id"]) is int}
        if (type(expected) is not int or len(seen_ids) != expected
                or len(seen_ids) != len(evidence["comments"])):
            evidence["errors"].append({"source": "comments", "error": "IncompleteCommentCount"})
        timeline = fetch(
            "timeline", lambda: get_issue_timeline(client, *target, errors=evidence["errors"]), []
        )
        # Retain only event metadata. Nested sources and actors may be private.
        seen_events = set()
        for event in timeline:
            if isinstance(event, dict) and isinstance(event.get("event"), str):
                metadata = {"event": event["event"]}
                if type(event.get("id")) is int:
                    key = (event["event"], event["id"])
                    if key in seen_events:
                        evidence["errors"].append({"source": "timeline", "error": "DuplicateEvent"})
                        continue
                    seen_events.add(key)
                    metadata["id"] = event["id"]
                if _timestamp(event.get("created_at")):
                    metadata["created_at"] = event["created_at"]
                evidence["timeline"].append(metadata)
        if getattr(client, "authenticated", False) is not True:
            evidence["errors"].append({"source": "verified_links", "error": "MissingVerifiedLinkCoverage"})
        try:
            evidence["pull_requests"] = find_referenced_prs(
                client, timeline, target=target, body=issue["body"],
                comments=evidence["comments"], errors=evidence["errors"],
                verified_discussions=evidence["verified_discussions"],
            )
        except PublicRepositoryError as error:
            # The root became restricted after the REST visibility preflight.
            evidence["errors"].append(fetch_error("repository", error))
            evidence.update(issue=None, comments=[], timeline=[], pull_requests=[],
                            verified_discussions=[], retrieval_status="failed",
                            fetched_at=datetime.now(timezone.utc).isoformat())
            return evidence
        except FETCH_ERRORS as error:
            evidence["errors"].append(fetch_error("pull_requests", error))
        # Record successfully checked sources, not just configured capabilities.
        failures = {error["source"].split("[")[0] for error in evidence["errors"]}
        if "timeline" in failures or "timeline_reference" in failures:
            failures.add("timeline_cross_references")
        if "pull_requests" not in failures:
            evidence["pr_discovery_scope"] = [s for s in DISCOVERY_SOURCES if s not in failures]

        for pr in evidence["pull_requests"]:
            pr_owner, pr_repo = pr["repository"].split("/", 1)
            ref = f"{pr['repository']}#{pr['number']}"
            # The collector emits `url`; detectors read `html_url`. Mirror
            # the value so both keys are always available downstream without
            # removing `url` (preserves the existing evidence JSON contract).
            if "html_url" not in pr and "url" in pr:
                pr["html_url"] = pr["url"]
            # Only a GitHub-established closing link may populate
            # `linked_issue`. Text mentions and timeline cross-references
            # stay in `relationship` and are classified more conservatively
            # by engine/evidence.py.
            if pr.get("relationship") == "verified_link":
                pr["linked_issue"] = issue_number
            _check_record(pr, "pull_requests", f"pull_request:{ref}", evidence["errors"])
            reviews = fetch(
                f"reviews:{ref}",
                lambda: get_pr_reviews(client, pr_owner, pr_repo, pr["number"],
                                       errors=evidence["errors"]),
                []
            )
            for review in reviews:
                _check_record(review, "reviews", f"reviews:{ref}", evidence["errors"])
                review["pr_number"] = pr["number"]
                review["repository"] = pr["repository"]
                evidence["reviews"].append(review)

    if issue is None:
        evidence["retrieval_status"] = "failed"
    elif evidence["errors"]:
        evidence["retrieval_status"] = "partial"
    evidence["fetched_at"] = datetime.now(timezone.utc).isoformat()
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("owner")
    parser.add_argument("repo")
    parser.add_argument("issue_number", type=int)
    args = parser.parse_args()
    client = GitHubClient()
    try:
        evidence = collect_evidence(client, args.owner, args.repo, args.issue_number)
        print(json.dumps(evidence, indent=2))
        if evidence["retrieval_status"] != "complete":
            raise SystemExit(1)
    except ValueError:
        parser.error("Invalid GitHub repository or issue number")
    finally:
        client.close()
