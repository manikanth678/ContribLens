from backend.github_client import collect_pages
from backend.inputs import parse_issue


def get_issue_timeline(client, owner, repo, issue_number, *, errors=None):
    owner, repo, issue_number = parse_issue(f"{owner}/{repo}", issue_number)
    return collect_pages(
        client, f"/repos/{owner}/{repo}/issues/{issue_number}/timeline", "timeline", errors
    )
