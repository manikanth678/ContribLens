from backend.inputs import parse_issue


def get_repository(client, owner, repo):
    return client.require_public(owner, repo)


def get_issue(client, owner, repo, issue_number):
    owner, repo, issue_number = parse_issue(f"{owner}/{repo}", issue_number)
    issue = client.get(
        f"/repos/{owner}/{repo}/issues/{issue_number}"
    )

    if "pull_request" in issue:
        raise ValueError("This number refers to a pull request, not an issue.")
    if issue["number"] != issue_number:
        raise ValueError("Unexpected GitHub issue number")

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
        "url": issue["html_url"],
        "created_at": issue["created_at"],
        "updated_at": issue["updated_at"],
        "closed_at": issue["closed_at"]
    }
