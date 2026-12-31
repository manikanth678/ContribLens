"""Read-only hosted check of the Actions token and Neovim's discussion reference."""

import os
import sys
from contextlib import closing
from datetime import UTC, datetime

import httpx

from backend.evidence import DISCOVERY_SOURCES
from backend.github_client import GitHubClient, GitHubRateLimitError
from backend.retriever import retrieve_evidence
from engine.schema import validate_evidence

REPOSITORY = "neovim/neovim"
ISSUE = 43518
DISCUSSION = 43502
ISSUE_URL = f"https://github.com/{REPOSITORY}/issues/{ISSUE}"
DISCUSSION_URL = f"https://github.com/{REPOSITORY}/discussions/{DISCUSSION}"

# Probe token access independently of the collector's issue-endpoint 404 fallback.
QUERY = """
query NeovimDiscussionSmoke($number: Int!) {
  repository(owner: "neovim", name: "neovim") {
    nameWithOwner
    visibility
    discussion(number: $number) { number url }
  }
}
"""


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def main() -> int:
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch":
        return _fail("This check requires a manual GitHub Actions run.")
    if os.getenv("ISSUE_URL") != ISSUE_URL:
        return _fail(f"This check only accepts {ISSUE_URL}.")
    if not os.getenv("GITHUB_TOKEN", "").strip():
        return _fail("Missing GitHub Actions token.")

    phase = "GraphQL discussion probe"
    try:
        with closing(GitHubClient()) as client:
            result = client.graphql(QUERY, {"number": DISCUSSION})
        repo = result["data"]["repository"]
        discussion = repo["discussion"]
        if (result.get("errors", []) != [] or repo["visibility"] != "PUBLIC"
                or repo["nameWithOwner"].lower() != REPOSITORY
                or type(discussion["number"]) is not int or discussion["number"] != DISCUSSION
                or discussion["url"].lower() != DISCUSSION_URL):
            return _fail("GraphQL did not confirm the expected public Neovim discussion.")
        print(f"GraphQL confirmed public discussion: {DISCUSSION_URL}")

        phase = "Neovim issue retrieval"
        evidence = retrieve_evidence(REPOSITORY, ISSUE)
        if evidence.get("retrieval_status") != "complete" or evidence.get("errors") != []:
            return _fail("Neovim retrieval was incomplete. Check token access and timeline quota.")
        validate_evidence(evidence, now=datetime.now(UTC))
        if (evidence["issue"]["html_url"].lower() != ISSUE_URL
                or set(evidence.get("pr_discovery_scope", [])) != set(DISCOVERY_SOURCES)):
            return _fail("Unexpected issue identity or incomplete PR discovery.")
        if not any(url.lower() == DISCUSSION_URL for url in evidence.get("verified_discussions", [])):
            return _fail("The collector did not verify Discussion #43502. Check the current issue references.")
    except GitHubRateLimitError:
        return _fail(f"{phase} hit a GitHub rate limit.")
    except httpx.HTTPStatusError as error:
        return _fail(f"{phase} failed (HTTP {error.response.status_code}).")
    except Exception:
        # Never echo remote bodies, exception text or credentials in hosted logs.
        return _fail(f"{phase} failed or returned invalid evidence.")

    print(f"Complete retrieval: {ISSUE_URL}; all discovery sources checked, discussion verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
