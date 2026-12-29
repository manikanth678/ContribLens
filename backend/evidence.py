import argparse
import json
from datetime import datetime, timezone

from backend.github_client import GitHubClient, fetch_error
from backend.inputs import parse_issue
from backend.issues import get_issue
from backend.comments import get_issue_comments
from backend.timeline import get_issue_timeline
from backend.pull_requests import FETCH_ERRORS, find_referenced_prs, get_pr_reviews


def collect_evidence(client, owner, repo, issue_number):
    owner, repo, issue_number = parse_issue(f"{owner}/{repo}", issue_number)
    scope = ["timeline_cross_references", "issue_body", "comments"]
    if getattr(client, "authenticated", False) is True:
        scope.append("verified_links")
    evidence = {
        "repository": f"{owner}/{repo}",
        "issue": None,
        "comments": [],
        "timeline": [],
        "pull_requests": [],
        "reviews": [],
        "fetched_at": None,
        "retrieval_status": "complete",
        "pr_discovery_scope": scope,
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
        evidence["comments"] = fetch(
            "comments", lambda: get_issue_comments(client, *target, errors=evidence["errors"]), []
        )
        # A missing Link header or a shifting page boundary can hide comments.
        expected = issue.get("comment_count")
        seen_ids = {c["id"] for c in evidence["comments"] if type(c["id"]) is int}
        if isinstance(expected, int) and len(seen_ids) < expected:
            evidence["errors"].append({"source": "comments", "error": "IncompleteCommentCount"})
        timeline = fetch(
            "timeline", lambda: get_issue_timeline(client, *target, errors=evidence["errors"]), []
        )
        # Source issue payloads may contain private data visible to the token.
        # Public PR details are collected separately after a visibility check.
        evidence["timeline"] = [
            {key: value for key, value in event.items() if key != "source"}
            for event in timeline if isinstance(event, dict)
        ]
        evidence["pull_requests"] = fetch(
            "pull_requests",
            lambda: find_referenced_prs(
                client, timeline, target=target, body=issue["body"],
                comments=evidence["comments"], errors=evidence["errors"]
            ),
            []
        )

        for pr in evidence["pull_requests"]:
            pr_owner, pr_repo = pr["repository"].split("/", 1)
            reviews = fetch(
                f"reviews:{pr['repository']}#{pr['number']}",
                lambda: get_pr_reviews(client, pr_owner, pr_repo, pr["number"],
                                       errors=evidence["errors"]),
                []
            )
            for review in reviews:
                review["pr_number"] = pr["number"]
                review["repository"] = pr["repository"]
                evidence["reviews"].append(review)

    if evidence["errors"]:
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
        if evidence["retrieval_status"] == "partial":
            raise SystemExit(1)
    except ValueError:
        parser.error("Invalid GitHub repository or issue number")
    finally:
        client.close()
