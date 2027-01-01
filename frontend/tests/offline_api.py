"""Run the real investigation API on loopback with in-memory GitHub responses."""

import os
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
import uvicorn


def synthetic_app():
    # The ASGI module also constructs a default app at import time. Keep the
    # entire test process independent of the operator's server configuration.
    with patch.dict(os.environ, GITHUB_TOKEN=""):
        from api.app import create_app
        from tests.api.conftest import REPO, SLUG, TOKEN, GitHub
        from tests.test_evidence_reliability import add_pr
        from tests.test_retriever import comment

    github = GitHub()
    today = datetime.now(UTC)
    recent = (today - timedelta(days=1)).isoformat()
    old = (today - timedelta(days=104)).isoformat()
    pr = add_pr(github.routes, SLUG)
    github.routes[pr].update(created_at=recent, updated_at=recent)

    # 23: complete, no competition observed. 24: an offer and a PR mention.
    # 25: a withdrawal cannot clear the assignment and verified open PR.
    # 26: stale activity. 27: an assignment survives a missing comment.
    for number in range(23, 28):
        github.add_issue(number)
        path = f"{REPO}/issues/{number}"
        issue = github.routes[path]
        stamp = old if number == 26 else recent
        issue.update(created_at=stamp, updated_at=stamp)
        if number in (24, 25):
            texts = ["I'd like to work on this."]
            if number == 24:
                issue["body"] = github.routes[pr]["html_url"]
            else:
                texts.append("I withdraw my offer.")
                ref = github.routes["IssueLinks:25"]["data"]["repository"]["issue"]
                ref["closedByPullRequestsReferences"].update(
                    nodes=[{"number": 5, "repository": {"nameWithOwner": SLUG, "visibility": "PUBLIC"}}],
                    totalCount=1,
                )
            issue["comments"] = len(texts)
            github.routes[path + "/comments"] = [
                dict(comment(SLUG, number, cid, body), author_association="NONE",
                     created_at=recent, updated_at=recent)
                for cid, body in enumerate(texts, 1107)
            ]
        if number in (25, 27):
            issue["assignees"] = [{"login": "maintainer"}]
        if number == 27:
            issue["comments"] = 1

    def respond(request: httpx.Request):
        # Unknown issues (including #28) are synthetic missing-root controls.
        if request.url.path != "/graphql" and request.url.path not in github.routes:
            return httpx.Response(404)
        return github.handle(request)

    with patch.dict(os.environ, GITHUB_TOKEN=TOKEN):
        return create_app(transport_factory=lambda: httpx.MockTransport(respond))


def loopback_only(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname"):
        host = args[1][0] if event == "socket.connect" else args[0]
        if host not in ("127.0.0.1", "::1"):
            raise RuntimeError("External network access disabled in synthetic mode")


if __name__ == "__main__":
    sys.addaudithook(loopback_only)
    uvicorn.run(synthetic_app(), host="127.0.0.1", port=8123, access_log=False,
                proxy_headers=False, server_header=False, ws="none")
