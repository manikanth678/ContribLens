"""Present live and saved classifications with the same exit policy."""

from __future__ import annotations

import json
import re
import sys

from engine.explainer import explain


_SOURCES = {
    "issue", "issue_body", "comments", "comment", "repository", "pull_request", "pull_requests",
    "timeline", "timeline_reference", "verified_links", "reviews", "discussion", "evidence", "retrieval",
    "pr_discovery_scope",
}
_ERRORS = {
    "HTTPStatusError", "ReadTimeout", "ConnectTimeout", "ConnectError", "RequestBudgetError",
    "GitHubRateLimitError", "PublicRepositoryError", "MissingVerifiedLinkCoverage", "GraphQLError",
    "PaginationLimitError", "LinkLimitExceeded", "CandidateLimitExceeded", "IncompleteCommentCount",
    "MissingAuthorMetadata", "InvalidRecord", "MissingDiscoveryCoverage", "MissingCollection",
    "InvalidPageInfo", "DuplicateLink", "DuplicateEvent", "UnavailableLinkedPR", "InvalidTimestamp",
    "InvalidDiscoveryScope",
}


def print_result(evidence, result, *, as_json: bool) -> int:
    data = evidence if isinstance(evidence, dict) else {}
    retrieval = data.get("retrieval_status")
    if retrieval not in ("complete", "partial", "failed"):
        retrieval = "invalid"
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if as_json:
        print(json.dumps(result, indent=2))
    else:
        print(explain(result))
        print(f"\nRetrieval: {retrieval}")

    # An old but valid capture is a completed classification. Malformed
    # evidence must not report success just because it asserts "complete".
    stale = any(s["kind"] in ("stale", "stale_capture") for s in result["signals"])
    if retrieval == "complete" and (result["status"] != "gray" or stale):
        return 0
    if retrieval == "complete":
        print("Invalid evidence or classification failure.", file=sys.stderr)
    elif as_json:
        print(f"Retrieval: {retrieval}", file=sys.stderr)
    errors = data.get("errors")
    for error in errors if isinstance(errors, list) else ():
        if not isinstance(error, dict):
            continue
        source = str(error.get("source", "")).partition(":")[0]
        if re.sub(r"\[\d+\]$", "", source) not in _SOURCES:
            source = "unknown"
        code = error.get("error")
        if not isinstance(code, str) or code not in _ERRORS:
            code = "RetrievalError"
        status = error.get("status")
        detail = f" HTTP {status}" if type(status) is int and 400 <= status <= 599 else ""
        print(f"Retrieval error ({source}) {code}{detail}", file=sys.stderr)
    return 2
