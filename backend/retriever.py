"""Minimal GitHub API retriever.

Temporary implementation until Person A's full retriever lands. Fetches issue,
comments and PRs mentioning the issue using the GitHub REST API and returns
an evidence dict matching docs/evidence_schema.md.
"""

from __future__ import annotations

import json
import os
import urllib.request
from urllib.error import HTTPError
from urllib.parse import quote

API = "https://api.github.com"


def _get(url: str, token: str) -> tuple[int, object]:
    req = urllib.request.Request(url)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "claimtrace")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, {"message": str(exc)}
    except Exception as exc:
        return 0, {"message": f"network error: {exc}"}


def _map_issue(raw: dict) -> dict:
    return {
        "number": raw["number"],
        "title": raw.get("title", ""),
        "body": raw.get("body") or "",
        "state": raw["state"],
        "author": (raw.get("user") or {}).get("login", ""),
        "created_at": raw["created_at"],
        "updated_at": raw["updated_at"],
        "closed_at": raw.get("closed_at"),
        "html_url": raw["html_url"],
        "assignees": [a["login"] for a in (raw.get("assignees") or [])],
    }


def _map_comment(raw: dict) -> dict:
    return {
        "author": (raw.get("user") or {}).get("login", ""),
        "author_association": raw.get("author_association", "NONE"),
        "body": raw.get("body") or "",
        "created_at": raw["created_at"],
        "html_url": raw["html_url"],
    }


def _map_pr(raw: dict, issue_number: int) -> dict:
    pr_data = raw.get("pull_request") or {}
    return {
        "number": raw["number"],
        "title": raw.get("title", ""),
        "body": raw.get("body") or "",
        "state": raw.get("state", "open"),
        "merged": bool(pr_data.get("merged_at")),
        "merged_at": pr_data.get("merged_at"),
        "author": (raw.get("user") or {}).get("login", ""),
        "linked_issue": issue_number,
        "html_url": raw["html_url"],
    }


def _fallback_issue(slug: str, number: int) -> dict:
    return {
        "number": number, "title": "", "body": "", "state": "open",
        "author": "", "created_at": "2026-12-10T00:00:00Z",
        "updated_at": "2026-12-10T00:00:00Z", "closed_at": None,
        "html_url": f"https://github.com/{slug}/issues/{number}",
        "assignees": [],
    }


def retrieve_evidence(slug: str, number: int) -> dict:
    token = os.environ.get("GITHUB_TOKEN", "")
    errors: list[str] = []

    status, issue_raw = _get(f"{API}/repos/{slug}/issues/{number}", token)
    if status != 200 or not isinstance(issue_raw, dict):
        return {
            "issue": _fallback_issue(slug, number),
            "comments": [],
            "pull_requests": [],
            "retrieval_status": "failed",
            "errors": [f"HTTP {status} fetching issue {slug}#{number}"],
        }

    if "pull_request" in issue_raw:
        return {
            "issue": _map_issue(issue_raw),
            "comments": [],
            "pull_requests": [],
            "retrieval_status": "failed",
            "errors": [f"{slug}#{number} is a pull request, not an issue"],
        }

    c_status, comments_raw = _get(
        f"{API}/repos/{slug}/issues/{number}/comments?per_page=100", token
    )
    if c_status != 200 or not isinstance(comments_raw, list):
        errors.append(f"HTTP {c_status} fetching comments")
        comments_raw = []

    q = quote(f"repo:{slug} is:pr in:body #{number}")
    s_status, search_raw = _get(
        f"{API}/search/issues?q={q}&per_page=50", token
    )
    prs: list[dict] = []
    if s_status != 200 or not isinstance(search_raw, dict):
        errors.append(f"HTTP {s_status} searching linked PRs")
    else:
        for p in search_raw.get("items", []):
            text = f"{p.get('title', '')}\n{p.get('body', '')}"
            if f"#{number}" in text or f"{slug}#{number}" in text:
                prs.append(_map_pr(p, number))

    return {
        "issue": _map_issue(issue_raw),
        "comments": [_map_comment(c) for c in comments_raw],
        "pull_requests": prs,
        "retrieval_status": "complete" if not errors else "partial",
        "errors": errors,
    }
