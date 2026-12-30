"""Bounded public repository and issue discovery through GitHub REST search."""

from backend.github_client import check_public_record, collect_records
from backend.inputs import parse_repository


def _literal(value: str) -> str:
    # Keep caller-supplied text inside one phrase, including label names with spaces.
    if (not isinstance(value, str) or not value.strip() or len(value) > 256
            or not value.isprintable() or '"' in value or "\\" in value):
        raise ValueError("Use 1–256 printable characters without quotes or backslashes")
    return f'"{value.strip()}"'


def _validate_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Search limit must be an integer from 1 to 1000")


def _public_items(result, project):
    """Keep valid search results even if a sibling is malformed or out of scope."""
    items = collect_records(result["items"], "search", [], project)
    incomplete = result["incomplete_results"] or len(items) != len(result["items"])
    return {**result, "items": items, "incomplete_results": incomplete}


def search_repositories(client, keyword: str, language: str | None = None, limit: int = 20):
    _validate_limit(limit)
    query = f"{_literal(keyword)} is:public"
    if language is not None:
        query += f" language:{_literal(language)}"
    result = client.search("/search/repositories", query, limit)

    def project(repo):
        if repo.get("private") is not False or repo.get("visibility", "public") != "public":
            return None
        owner, name = parse_repository(repo["full_name"])
        return {
            "full_name": f"{owner}/{name}",
            "description": repo.get("description"),
            "language": repo.get("language"),
            "stargazers_count": repo.get("stargazers_count"),
            "html_url": f"https://github.com/{owner}/{name}",
        }

    return _public_items(result, project)


def search_issues(client, repository: str, keyword: str = "", state: str = "open",
                  labels=(), limit: int = 20):
    """List issues by default. Repeated labels require all labels to match."""
    _validate_limit(limit)
    owner, repo = parse_repository(repository)
    if state not in ("open", "closed", "all"):
        raise ValueError("Issue state must be open, closed or all")
    if isinstance(labels, str):
        labels = (labels,)
    parts = [] if keyword == "" else [_literal(keyword)]
    parts.extend([f"repo:{owner}/{repo}", "is:public", "is:issue"])
    if state != "all":
        parts.append(f"state:{state}")
    parts.extend(f"label:{_literal(label)}" for label in labels)

    client.require_public(owner, repo)
    result = client.search("/search/issues", " ".join(parts), limit)
    def project(issue):
        check_public_record(issue, f"{owner}/{repo}")
        if "pull_request" in issue or "repository_url" not in issue:
            return None
        number = issue["number"]
        if (type(number) is not int or number <= 0 or issue["state"] not in ("open", "closed")
                or not isinstance(issue["title"], str) or not isinstance(issue["labels"], list)
                or not all(isinstance(label["name"], str) for label in issue["labels"])):
            raise ValueError("Invalid issue from GitHub")
        return {
            "number": number,
            "title": issue["title"],
            "state": issue["state"],
            "labels": [label["name"] for label in issue["labels"]],
            "html_url": f"https://github.com/{owner}/{repo}/issues/{number}",
        }

    return _public_items(result, project)
