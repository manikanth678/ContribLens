"""Parse only GitHub.com references, never URLs to request directly."""

import re


_SLUG = r"([A-Za-z0-9](?:[A-Za-z0-9_-]{0,37}[A-Za-z0-9])?)/([A-Za-z0-9_.-]{1,100})"
_GITHUB = r"(?ai:https://github\.com)/"
_SUFFIX = r"/?(?:\?[^#\s\\]*)?(?:#[^#\s\\]*)?"
_REPOSITORY = re.compile(_GITHUB + _SLUG + _SUFFIX)
_ISSUE = re.compile(_GITHUB + _SLUG + r"/issues/([1-9][0-9]{0,18})" + _SUFFIX)


def _clean(value: str) -> str:
    if (not isinstance(value, str) or not value.isprintable()
            or re.search(r"%(?![A-Fa-f0-9]{2})", value)):
        raise ValueError("Expected a GitHub reference")
    return value.strip()


def parse_repository(value: str) -> tuple[str, str]:
    """Accept owner/repo or a GitHub HTTPS web or clone URL."""
    value = _clean(value)
    if match := _REPOSITORY.fullmatch(value):
        value = f"{match[1]}/{match[2]}".removesuffix(".git")
    match = re.fullmatch(_SLUG, value)
    if not match or match[2] in (".", ".."):
        raise ValueError("Expected owner/repo or https://github.com/owner/repo")
    return match[1], match[2]


def parse_issue(value: str, number: int | str | None = None) -> tuple[str, str, int]:
    """Accept an issue URL (including comment anchors), or repository and number."""
    value = _clean(value)
    match = _ISSUE.fullmatch(value)
    if match:
        if number is not None:
            raise ValueError("Supply the issue number only once")
        value = f"{match[1]}/{match[2]}"
        number = match[3]
    owner, repo = parse_repository(value)
    if not isinstance(number, (int, str)) or not re.fullmatch(r"[1-9][0-9]{0,18}", str(number)):
        raise ValueError("Expected a positive issue number or GitHub issue URL")
    return owner, repo, int(number)


def verify_source_url(value, expected):
    """Only accept the canonical API-supplied web link for this record."""
    if not isinstance(value, str) or value.lower() != expected.lower():
        raise ValueError("Unexpected GitHub source URL")
    return value
