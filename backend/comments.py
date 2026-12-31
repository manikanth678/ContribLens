from backend.github_client import check_public_record, collect_pages, collect_records
from backend.inputs import parse_issue, verify_source_url


def get_issue_comments(client, owner, repo, issue_number, *, errors=None):
    owner, repo, issue_number = parse_issue(f"{owner}/{repo}", issue_number)
    data = collect_pages(
        client, f"/repos/{owner}/{repo}/issues/{issue_number}/comments", "comments", errors
    )

    def parse(comment):
        check_public_record(comment, f"{owner}/{repo}")
        cid = comment["id"]
        if type(cid) is not int or cid <= 0 or not isinstance(comment["body"], str):
            raise ValueError("Invalid issue comment")
        url = f"https://github.com/{owner}/{repo}/issues/{issue_number}#issuecomment-{cid}"
        return {
            "id": cid,
            "author": (comment.get("user") or {}).get("login"),
            "author_association": comment.get("author_association"),
            "body": comment["body"],
            "url": verify_source_url(comment["html_url"], url),
            "created_at": comment["created_at"],
            "updated_at": comment.get("updated_at")
        }

    return collect_records(data, "comments", errors, parse)
