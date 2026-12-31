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


# Explicit attribution categories for competing-work analysis.
#
# Only `verified_link` represents a relationship GitHub itself established
# (closing reference via `linked_issue` or `relationship == "verified_link"`).
# Everything else is derived from PR text or collector metadata and must be
# treated conservatively. `unknown_relationship` is represented by ``None``
# from ``_attribution`` so that no signal is emitted — we never invent a
# relationship GitHub has not established.
ATTRIBUTION_CATEGORIES = (
    "verified_link",
    "explicit_issue_reference",
    "probable_scope_overlap",
    "incidental_mention",
    "unknown_relationship",
)

# Collector-discovered relationship values that mean "the issue references
# this PR" but not "GitHub verified a closing link". They map to
# `probable_scope_overlap` so the classifier stays conservative.
_COLLECTOR_RELATIONSHIPS = ("cross_reference", "pr_url", "number_reference")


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
    match = GITHUB_RECORD.fullmatch(url)
    return match[1] if match else ""


def _pr_url(pr: dict) -> str:
    """Read the PR URL regardless of whether the collector emitted
    `html_url` or the legacy `url` field."""
    return pr.get("html_url") or pr.get("url") or ""


_TARGETS_ISSUE = re.compile(
    r"\b(?:fix(?:es|ed|ing)?|clos(?:e|es|ed|ing)|resolv(?:e|es|ed|ing)|"
    r"address(?:es|ed|ing)?|implement(?:s|ed|ing)?|part of|fix for)\s*:?\s*(?:issue\s*)?$",
    re.I,
)
_UNCERTAIN_TARGET = re.compile(r"\b(?:not|never|doesn't|won't|cannot|if|might|may)\b[^.!?]*$", re.I)


def _attribution(pr: dict, issue_number: int, repo_slug: str) -> str | None:
    """Classify the strength of a PR's relationship to an issue.

    Returns one of ``ATTRIBUTION_CATEGORIES`` except ``unknown_relationship``
    (represented by ``None`` so no signal is emitted). Only ``verified_link``
    is established by GitHub itself.
    """
    # 1. GitHub-established link: collector sets `linked_issue` for verified
    #    closing references, and also exposes `relationship == "verified_link"`.
    if (pr.get("linked_issue") == issue_number
            or pr.get("relationship") == "verified_link"):
        return "verified_link"

    pr_slug = pr.get("repository") or _repo_slug_from_url(_pr_url(pr))
    same_repo = pr_slug.lower() == repo_slug.lower()
    slug = re.escape(repo_slug)
    # A bare #N belongs to the PR's repository, including inside a fork.
    prefixes = [rf"{slug}#", rf"https://github\.com/{slug}/issues/"]
    if same_repo:
        prefixes.append("#")
    reference = re.compile(rf"(?<![\w./-])(?:{'|'.join(prefixes)}){issue_number}\b", re.I)
    mention = False
    for line in prose(f"{pr.get('title', '')}\n{pr.get('body') or ''}"):
        for match in reference.finditer(line):
            prefix = line[max(0, match.start() - 100):match.start()]
            if (_TARGETS_ISSUE.search(prefix)
                    and not _UNCERTAIN_TARGET.search(prefix)
                    and not line[match.end():].startswith("?")):
                return "explicit_issue_reference"
            mention = True
    if mention:
        return "incidental_mention"
    # Collector-discovered references (timeline cross-reference, pasted PR URL,
    # bare number reference) are stronger than incidental text but still not
    # GitHub-verified.
    if pr.get("relationship") in _COLLECTOR_RELATIONSHIPS:
        return "probable_scope_overlap"
    return None


def _pr_timestamps(pr: dict) -> dict[str, str]:
    """PR lifecycle timestamps for time-aware evidence analysis.

    Additive to the existing evidence JSON contract; no existing keys are
    renamed or removed.
    """
    out: dict[str, str] = {}
    for name in ("created_at", "updated_at", "closed_at", "merged_at"):
        if pr.get(name):
            out[f"pr_{name}"] = pr[name]
    return out


def _classify_pr_signal(pr: dict, attribution: str) -> Signal:
    pr_url = _pr_url(pr)
    slug = pr.get("repository") or _repo_slug_from_url(pr_url)
    label = f"{slug}#{pr['number']}"
    merged = bool(pr.get("merged"))
    state = pr.get("state")

    if merged and attribution == "verified_link":
        kind, text = "merged_linked_pr", f"Linked PR {label} was merged."
    elif merged:
        kind, text = (
            "possible_competing_pr",
            f"Merged PR {label} mentions a fix; its link is unverified.",
        )
    elif state == "closed":
        kind, text = (
            "closed_unmerged_pr",
            f"Related PR {label} was closed without merging.",
        )
    elif attribution == "probable_scope_overlap":
        kind, text = (
            "possible_competing_pr",
            f"Open PR {label} was referenced; its scope is unclear.",
        )
    elif attribution == "incidental_mention":
        kind, text = (
            "open_linked_pr",
            f"Open PR {label} mentions the issue; its scope is unclear.",
        )
    elif attribution == "verified_link":
        kind, text = (
            "open_linked_pr",
            f"GitHub links open PR {label} to this issue.",
        )
    else:
        kind, text = (
            "open_linked_pr",
            f"Open PR {label} explicitly describes work on this issue.",
        )

    extra: dict[str, Any] = {
        "pr_number": pr["number"],
        "repository": slug,
        "attribution": attribution,
        **_pr_timestamps(pr),
    }
    return Signal(
        kind=kind,
        source="pr",
        author=pr.get("author") or "",
        text=text,
        url=pr_url or None,
        created_at=parse_iso(pr["merged_at"]) if pr.get("merged_at") else None,
        extra=extra,
    )


def detect_linked_prs(evidence: dict) -> list[Signal]:
    """Find PRs GitHub links to the issue or collector-discovered references."""
    issue = evidence["issue"]
    issue_number = issue["number"]
    repo_slug = _repo_slug_from_url(issue.get("html_url", "")) or evidence.get("repository", "")
    signals: list[Signal] = []
    for pr in evidence.get("pull_requests", []):
        attribution = _attribution(pr, issue_number, repo_slug)
        # The eight-key legacy collector export predates `relationship`. Its
        # open candidates are still discovered references, even without prose.
        if (not attribution and pr.get("state") == "open"
                and "relationship" not in pr
                and ("repository" in evidence or "pr_discovery_scope" in evidence)):
            attribution = "probable_scope_overlap"
        if attribution:
            signals.append(_classify_pr_signal(pr, attribution))
    return signals


def detect_competing_prs(
    evidence: dict, signals: list[Signal] | None = None
) -> list[Signal]:
    """Informational: multiple open PRs independently target the same issue."""
    if signals is None:
        signals = detect_linked_prs(evidence)
    linked = [
        s for s in signals
        if s.kind == "open_linked_pr"
        and s.extra.get("attribution") in ("verified_link", "explicit_issue_reference")
    ]
    if len(linked) >= 2:
        return [
            Signal(
                kind="competing_prs",
                source="pr",
                text=f"{len(linked)} open PRs target this issue",
                extra={
                    "pr_numbers": [s.extra["pr_number"] for s in linked],
                    "pr_urls": [s.url for s in linked],
                },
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
        if normalized in (
            "needs triage", "needs clarification", "needs more info", "awaiting feedback"
        ):
            signals.append(Signal(
                "triage_hold", "issue",
                text=f"Current issue label: {label}.",
                url=issue["html_url"],
            ))

    releases = {
        # A withdrawal cancels firm claims, maintainer-reported work, and
        # conditional offers, so a later withdrawal clears an earlier soft offer.
        "claim_withdrawn": {
            "ownership_claim", "maintainer_working", "conditional_interest"
        },
        "hold_released": {"maintainer_hold"},
    }

    def order(comment):
        anchor = comment["html_url"].rsplit("#issuecomment-", 1)[-1]
        return parse_iso(comment["created_at"]), len(anchor), anchor

    comments = sorted(evidence.get("comments", []), key=order)
    edits = {
        c["html_url"]: parse_iso(c["updated_at"])
        for c in comments if c.get("updated_at")
    }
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
            details: dict[str, Any] = {"author_association": association}
            if kind in releases:
                # Redacted or deleted authors can represent multiple people.
                if "[redacted]" in author.casefold() or author.casefold() == "ghost":
                    continue
                # A claim edited after the release may have been renewed. The
                # file export omits comment edit times; keep those claims.
                cleared = {
                    s.url for s in signals
                    if s.kind in releases[kind]
                    and s.author.casefold() == author.casefold()
                    and (
                        s.url == post["html_url"]
                        or (
                            (not collected or s.url in edits)
                            and edits.get(s.url, s.created_at) <= posted
                        )
                    )
                }
                if not cleared:
                    continue
                details["released_urls"] = sorted(cleared)
                signals = [
                    s for s in signals
                    if s.kind not in releases[kind] or s.url not in cleared
                ]
                emitted.difference_update(releases[kind])
            if kind not in emitted:
                signals.append(Signal(
                    kind, source, author, reason, post["html_url"], posted, details
                ))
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
    for event in evidence.get("timeline", []):
        if event.get("created_at"):
            times.append(parse_iso(event["created_at"]))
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
