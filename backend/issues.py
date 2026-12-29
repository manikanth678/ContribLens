from backend.inputs import parse_issue, verify_source_url


def get_repository(client, owner, repo):
    return client.require_public(owner, repo)


def get_issue(client, owner, repo, issue_number):
    owner, repo, issue_number = parse_issue(f"{owner}/{repo}", issue_number)
    issue = client.get(
        f"/repos/{owner}/{repo}/issues/{issue_number}"
    )

    if "pull_request" in issue:
        raise ValueError("This number refers to a pull request, not an issue.")
    if type(issue["number"]) is not int or issue["number"] != issue_number:
        raise ValueError("Unexpected GitHub issue number")
    if not isinstance(issue["assignees"], list) or not isinstance(issue["labels"], list):
        raise ValueError("Malformed issue collections")

    return {
        "number": issue["number"],
        "title": issue["title"],
        "body": issue["body"],
        "state": issue["state"],
        "author": (issue.get("user") or {}).get("login"),
        "author_association": issue.get("author_association"),
        "comment_count": issue.get("comments"),
        "labels": [
            label["name"] for label in issue["labels"]
        ],
        "assignees": [
            user["login"] for user in issue["assignees"]
        ],
        "url": verify_source_url(issue["html_url"], f"https://github.com/{owner}/{repo}/issues/{issue_number}"),
        "created_at": issue["created_at"],
        "updated_at": issue["updated_at"],
        "closed_at": issue["closed_at"]
    }
