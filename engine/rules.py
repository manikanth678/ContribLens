"""Deterministic detectors for ClaimTrace evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .schema import is_maintainer, parse_iso

# ---------------------------------------------------------------------------
# Pattern banks
# ---------------------------------------------------------------------------

ACTIVE_CLAIM_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"\bi(?:'ll| will) (?:take|work on|pick up|handle) (?:this|it)\b",
        r"\bi can (?:take|work on|pick up|handle) (?:this|it)\b",
        r"\bi(?:'m| am) (?:working on|on it|taking|handling) (?:this|it)\b",
        r"\bi(?:'ve| have) (?:got|taken) (?:this|it)\b",
        r"\bi(?:'m| am) on it\b",
        r"\bi(?:'ll| will) (?:submit|open) a pr\b",
        r"\bi can (?:submit|open) a pr\b",
        r"\bplease assign (?:me|this to me)\b",
        r"\bassign me\b",
    ]
]

INTENT_CLAIM_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"\bi(?:'d| would) like to (?:work on|take|pick up|handle) (?:this|it)\b",
        r"\bcan i (?:work on|take|pick up|handle) (?:this|it)\b",
        r"\bmay i (?:work on|take|pick up|handle) (?:this|it)\b",
        r"\bi want to (?:work on|take|pick up|handle) (?:this|it)\b",
        r"\bi(?:'m| am) interested in (?:working on|taking) (?:this|it)\b",
        r"\bi(?:'m| am) happy to (?:work on|take|pick up|handle) (?:this|it)\b",
    ]
]

MAINTAINER_HOLD_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"\b(?:let'?s |please )?wait(?:ing)?\b",
        r"\bhold (?:off|on)\b",
        r"\bneeds? (?:more )?(?:info|information|details|discussion|repro|design)\b",
        r"\bwe(?:'re| are) (?:still )?discussing\b",
        r"\bnot ready\b",
        r"\bpending (?:decision|discussion|design)\b",
        r"\bplease (?:hold|wait)\b",
        r"\bdon'?t (?:work on|start) (?:this|it)\b",
        r"\bdo not (?:work on|start) (?:this|it)\b",
        r"\b(?:this|it) (?:is|has been) (?:assigned|reserved)\b",
    ]
]


# ---------------------------------------------------------------------------
# Signal type
# ---------------------------------------------------------------------------

@dataclass
class Signal:
    kind: str
    source: str
    author: str = ""
    text: str = ""
    url: str | None = None
    created_at: datetime | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "kind": self.kind,
            "source": self.source,
            "author": self.author,
            "text": self.text,
            "url": self.url,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        if self.extra:
            d["extra"] = self.extra
        return d


# ---------------------------------------------------------------------------
# Issue-level detectors
# ---------------------------------------------------------------------------

def detect_issue_closed(issue: dict) -> Signal | None:
    if issue.get("state") == "closed":
        return Signal(
            kind="issue_closed",
            source="issue",
            text="Issue is closed",
            url=issue.get("html_url"),
        )
    return None


def detect_assignment(issue: dict) -> Signal | None:
    assignees = issue.get("assignees") or []
    if assignees:
        return Signal(
            kind="assigned",
            source="issue",
            text=f"Issue is assigned to {', '.join(assignees)}",
            url=issue.get("html_url"),
            extra={"assignees": list(assignees)},
        )
    return None


# ---------------------------------------------------------------------------
# PR detectors
# ---------------------------------------------------------------------------

def _repo_slug_from_url(url: str) -> str:
    if not url:
        return ""
    parts = url.rstrip("/").split("/")
    try:
        idx = parts.index("github.com")
    except ValueError:
        return ""
    if len(parts) >= idx + 3:
        return f"{parts[idx + 1]}/{parts[idx + 2]}"
    return ""


def _references_issue(text: str, repo_slug: str, issue_number: int) -> bool:
    if not text:
        return False
    if repo_slug and re.search(
        rf"{re.escape(repo_slug)}#{issue_number}\b", text, re.IGNORECASE
    ):
        return True
    if re.search(rf"(?<![\w/])#{issue_number}\b", text):
        return True
    return False


def _pr_is_linked(pr: dict, issue_number: int, repo_slug: str) -> bool:
    if pr.get("linked_issue") == issue_number:
        return True
    # Only a verified link can support an "already fixed" recommendation.
    if pr.get("merged"):
        return False
    text = f"{pr.get('title', '')}\n{pr.get('body', '')}"
    pr_slug = pr.get("repository") or _repo_slug_from_url(pr.get("html_url", ""))
    if pr_slug and repo_slug and pr_slug.lower() != repo_slug.lower():
        # A bare #N belongs to the PR's repository.
        return bool(re.search(rf"(?<![\w./-]){re.escape(repo_slug)}#{issue_number}\b", text, re.I))
    return _references_issue(text, repo_slug, issue_number)


def _classify_pr_signal(pr: dict) -> Signal:
    if pr.get("merged"):
        return Signal(
            kind="merged_linked_pr",
            source="pr",
            author=pr.get("author", ""),
            text=f"PR #{pr['number']} ({pr['title']}) is merged",
            url=pr.get("html_url"),
            created_at=parse_iso(pr["merged_at"]) if pr.get("merged_at") else None,
            extra={"pr_number": pr["number"]},
        )
    if pr.get("state") == "open":
        return Signal(
            kind="open_linked_pr",
            source="pr",
            author=pr.get("author", ""),
            text=f"PR #{pr['number']} ({pr['title']}) is open",
            url=pr.get("html_url"),
            extra={"pr_number": pr["number"]},
        )
    return Signal(
        kind="closed_unmerged_pr",
        source="pr",
        author=pr.get("author", ""),
        text=f"PR #{pr['number']} ({pr['title']}) was closed without merging",
        url=pr.get("html_url"),
        extra={"pr_number": pr["number"]},
    )


def detect_linked_prs(evidence: dict) -> list[Signal]:
    """Find PRs explicitly linked via `linked_issue` OR via text mention."""
    issue = evidence["issue"]
    issue_number = issue["number"]
    repo_slug = _repo_slug_from_url(issue.get("html_url", ""))
    signals: list[Signal] = []
    for pr in evidence.get("pull_requests", []):
        if _pr_is_linked(pr, issue_number, repo_slug):
            signals.append(_classify_pr_signal(pr))
    return signals


def detect_competing_prs(evidence: dict) -> list[Signal]:
    """Informational: 2+ PRs reference the same issue."""
    issue = evidence["issue"]
    issue_number = issue["number"]
    repo_slug = _repo_slug_from_url(issue.get("html_url", ""))
    linked = [
        pr for pr in evidence.get("pull_requests", [])
        if _pr_is_linked(pr, issue_number, repo_slug)
    ]
    if len(linked) >= 2:
        return [
            Signal(
                kind="competing_prs",
                source="pr",
                text=f"{len(linked)} PRs reference this issue",
                extra={"pr_numbers": [p["number"] for p in linked]},
            )
        ]
    return []


# ---------------------------------------------------------------------------
# Comment detectors
# ---------------------------------------------------------------------------

def analyze_comments(evidence: dict) -> list[Signal]:
    """Scan comments for claims, maintainer holds, and maintainer work."""
    signals: list[Signal] = []
    for comment in evidence.get("comments", []):
        body = comment.get("body") or ""
        author = comment.get("author", "")
        association = comment.get("author_association", "NONE")
        url = comment.get("html_url")
        created_at = (
            parse_iso(comment["created_at"]) if comment.get("created_at") else None
        )
        maintainer = is_maintainer(association)

        active = any(p.search(body) for p in ACTIVE_CLAIM_PATTERNS)
        intent = any(p.search(body) for p in INTENT_CLAIM_PATTERNS)

        if maintainer and active:
            signals.append(
                Signal(
                    kind="maintainer_working",
                    source="comment",
                    author=author,
                    text=body.strip(),
                    url=url,
                    created_at=created_at,
                )
            )
        elif active or intent:
            signals.append(
                Signal(
                    kind="ownership_claim",
                    source="comment",
                    author=author,
                    text=body.strip(),
                    url=url,
                    created_at=created_at,
                )
            )

        if maintainer and any(p.search(body) for p in MAINTAINER_HOLD_PATTERNS):
            signals.append(
                Signal(
                    kind="maintainer_hold",
                    source="comment",
                    author=author,
                    text=body.strip(),
                    url=url,
                    created_at=created_at,
                )
            )

    return signals


# ---------------------------------------------------------------------------
# Staleness
# ---------------------------------------------------------------------------

def latest_evidence_time(evidence: dict) -> datetime:
    """Most recent timestamp anywhere in the evidence."""
    issue = evidence["issue"]
    times = [parse_iso(issue["updated_at"])]
    for c in evidence.get("comments", []):
        if c.get("created_at"):
            times.append(parse_iso(c["created_at"]))
    for pr in evidence.get("pull_requests", []):
        if pr.get("merged_at"):
            times.append(parse_iso(pr["merged_at"]))
    return max(times)


def detect_staleness(
    evidence: dict, now: datetime, max_age_days: int
) -> Signal | None:
    latest = latest_evidence_time(evidence)
    age = now - latest
    if age > timedelta(days=max_age_days):
        return Signal(
            kind="stale",
            source="issue",
            text=(
                f"Most recent evidence is {age.days} days old "
                f"(threshold {max_age_days})"
            ),
            url=evidence["issue"].get("html_url"),
            extra={"age_days": age.days},
        )
    return None
