"""Deterministic detectors for ClaimTrace evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .intent import (
    ACTIVE_CLAIM_PATTERNS as ACTIVE_CLAIM_PATTERNS,
    INTENT_CLAIM_PATTERNS as INTENT_CLAIM_PATTERNS,
    MAINTAINER_HOLD_PATTERNS as MAINTAINER_HOLD_PATTERNS,
    prose,
    statements,
)
from .schema import GITHUB_RECORD, is_maintainer, parse_iso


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
    match = GITHUB_RECORD.fullmatch(url)
    return match[1] if match else ""


_TARGETS_ISSUE = re.compile(
    r"\b(?:fix(?:es|ed|ing)?|clos(?:e|es|ed|ing)|resolv(?:e|es|ed|ing)|"
    r"address(?:es|ed|ing)?|implement(?:s|ed|ing)?|part of|fix for)\s*:?\s*(?:issue\s*)?$",
    re.I,
)
_UNCERTAIN_TARGET = re.compile(r"\b(?:not|never|doesn't|won't|cannot|if|might|may)\b[^.!?]*$", re.I)


def _attribution(pr: dict, issue_number: int, repo_slug: str) -> str | None:
    """Distinguish a verified link, an explicit target, and an incidental mention."""
    if pr.get("linked_issue") == issue_number:
        return "verified"
    pr_slug = pr.get("repository") or _repo_slug_from_url(pr.get("html_url", ""))
    same_repo = pr_slug.lower() == repo_slug.lower()
    slug = re.escape(repo_slug)
    # A bare #N belongs to the PR's repository, including inside a fork.
    prefixes = [rf"{slug}#", rf"https://github\.com/{slug}/issues/"]
    if same_repo:
        prefixes.append("#")
    reference = re.compile(rf"(?<![\w./-])(?:{'|'.join(prefixes)}){issue_number}\b", re.I)
    mention = False
    for line in prose(f"{pr['title']}\n{pr.get('body') or ''}"):
        for match in reference.finditer(line):
            prefix = line[max(0, match.start() - 100):match.start()]
            if (_TARGETS_ISSUE.search(prefix) and not _UNCERTAIN_TARGET.search(prefix)
                    and not line[match.end():].startswith("?")):
                return "targeted"
            mention = True
    if mention and not pr["merged"]:
        return "mention"
    if pr["state"] == "open" and pr.get("relationship") in ("cross_reference", "pr_url", "number_reference"):
        return "possible"
    return None


def _classify_pr_signal(pr: dict, attribution: str) -> Signal:
    slug = _repo_slug_from_url(pr["html_url"])
    label = f"{slug}#{pr['number']}"
    if pr["merged"] and attribution == "verified":
        kind, text = "merged_linked_pr", f"Linked PR {label} was merged."
    elif pr["merged"]:
        kind, text = "possible_competing_pr", f"Merged PR {label} mentions a fix; its link is unverified."
    elif pr["state"] == "closed":
        kind, text = "closed_unmerged_pr", f"Related PR {label} was closed without merging."
    elif attribution == "possible":
        kind, text = "possible_competing_pr", f"Open PR {label} was referenced; its scope is unclear."
    elif attribution == "mention":
        kind, text = "open_linked_pr", f"Open PR {label} mentions the issue; its scope is unclear."
    elif attribution == "verified":
        kind, text = "open_linked_pr", f"GitHub links open PR {label} to this issue."
    else:
        kind, text = "open_linked_pr", f"Open PR {label} explicitly describes work on this issue."
    return Signal(
        kind=kind,
        source="pr",
        author=pr.get("author", ""),
        text=text,
        url=pr.get("html_url"),
        created_at=parse_iso(pr["merged_at"]) if pr.get("merged_at") else None,
        extra={"pr_number": pr["number"], "repository": slug, "attribution": attribution},
    )


def detect_linked_prs(evidence: dict) -> list[Signal]:
    """Find PRs explicitly linked via `linked_issue` OR via text mention."""
    issue = evidence["issue"]
    issue_number = issue["number"]
    repo_slug = _repo_slug_from_url(issue.get("html_url", ""))
    signals: list[Signal] = []
    for pr in evidence.get("pull_requests", []):
        attribution = _attribution(pr, issue_number, repo_slug)
        # The eight-key collector export predates `relationship`. Its open
        # candidates are still discovered references, even without prose.
        if (not attribution and pr["state"] == "open" and "relationship" not in pr
                and ("repository" in evidence or "pr_discovery_scope" in evidence)):
            attribution = "possible"
        if attribution:
            signals.append(_classify_pr_signal(pr, attribution))
    return signals


def detect_competing_prs(evidence: dict, signals: list[Signal] | None = None) -> list[Signal]:
    """Informational: multiple open PRs independently target the same issue."""
    if signals is None:
        signals = detect_linked_prs(evidence)
    linked = [
        s for s in signals if s.kind == "open_linked_pr" and s.extra["attribution"] in ("verified", "targeted")
    ]
    if len(linked) >= 2:
        return [
            Signal(
                kind="competing_prs",
                source="pr",
                text=f"{len(linked)} open PRs target this issue",
                extra={"pr_numbers": [s.extra["pr_number"] for s in linked],
                       "pr_urls": [s.url for s in linked]},
            )
        ]
    return []


# ---------------------------------------------------------------------------
# Comment detectors
# ---------------------------------------------------------------------------

def analyze_comments(evidence: dict) -> list[Signal]:
    """Resolve the reporter's offer and subsequent comments in chronological order."""
    issue = evidence["issue"]
    signals: list[Signal] = []
    for label in issue.get("labels", []):
        normalized = re.sub(r"[-_: ]+", " ", label.strip().lower()).removeprefix("status ")
        if normalized in ("needs triage", "needs clarification", "needs more info", "awaiting feedback"):
            signals.append(Signal("triage_hold", "issue", text=f"Current issue label: {label}.",
                                  url=issue["html_url"]))

    releases = {"claim_withdrawn": {"ownership_claim", "maintainer_working"},
                "hold_released": {"maintainer_hold"}}

    def order(comment):
        anchor = comment["html_url"].rsplit("#issuecomment-", 1)[-1]
        return parse_iso(comment["created_at"]), len(anchor), anchor

    comments = sorted(evidence.get("comments", []), key=order)
    edits = {c["html_url"]: parse_iso(c["updated_at"]) for c in comments if c.get("updated_at")}
    # The issue's last activity is an upper bound on changes to the body.
    edits[issue["html_url"]] = parse_iso(issue["updated_at"])
    collected = "repository" in evidence or "pr_discovery_scope" in evidence
    for post in [issue, *comments]:
        author = post["author"]
        association = post.get("author_association", "NONE")
        source = "issue" if post is issue else "comment"
        posted = parse_iso(post["created_at"])
        emitted = set()
        for kind, reason in statements(post.get("body") or "", is_maintainer(association)):
            details = {"author_association": association}
            if kind in releases:
                # Redacted or deleted authors can represent multiple people.
                if "[redacted]" in author.casefold() or author.casefold() == "ghost":
                    continue
                # A claim edited after the release may have been renewed. The
                # file export omits comment edit times; keep those claims.
                cleared = {s.url for s in signals if s.kind in releases[kind]
                           and s.author.casefold() == author.casefold()
                           and (s.url == post["html_url"] or (
                               (not collected or s.url in edits)
                               and edits.get(s.url, s.created_at) <= posted))}
                if not cleared:
                    continue
                details["released_urls"] = sorted(cleared)
                signals = [s for s in signals if s.kind not in releases[kind] or s.url not in cleared]
                emitted.difference_update(releases[kind])
            if kind not in emitted:
                signals.append(Signal(kind, source, author, reason, post["html_url"], posted, details))
                emitted.add(kind)

    return signals


# ---------------------------------------------------------------------------
# Staleness
# ---------------------------------------------------------------------------

def latest_evidence_time(evidence: dict) -> datetime:
    """Only issue activity can establish freshness for a Green recommendation."""
    issue = evidence["issue"]
    times = [parse_iso(issue["updated_at"])]
    for c in evidence.get("comments", []):
        if c.get("created_at"):
            times.append(parse_iso(c["created_at"]))
        if c.get("updated_at"):
            times.append(parse_iso(c["updated_at"]))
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
