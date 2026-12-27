from backend.github_client import collect_pages
from backend.inputs import parse_issue


def get_issue_comments(client, owner, repo, issue_number, *, errors=None):
    owner, repo, issue_number = parse_issue(f"{owner}/{repo}", issue_number)
    data = collect_pages(
        client, f"/repos/{owner}/{repo}/issues/{issue_number}/comments", "comments", errors
    )

    return [
        {
            "id": comment["id"],
            "author": (comment.get("user") or {}).get("login"),
            "author_association": comment["author_association"],
            "body": comment["body"],
            "url": comment["html_url"],
            "created_at": comment["created_at"],
            "updated_at": comment["updated_at"]
        }
        for comment in data
    ]
