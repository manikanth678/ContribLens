"""Run with python -m backend."""

import argparse
import json
import sys

import httpx

from backend.contract import to_classifier_evidence, write_evidence
from backend.discovery import search_issues, search_repositories
from backend.evidence import collect_evidence
from backend.github_client import GitHubClient, GitHubRateLimitError
from backend.inputs import parse_issue


def main(argv=None):
    parser = argparse.ArgumentParser(description="Discover and investigate public GitHub issues")
    commands = parser.add_subparsers(dest="command", required=True)
    repos = commands.add_parser("repos", help="Search public repositories")
    repos.add_argument("keyword")
    repos.add_argument("--language")
    issues = commands.add_parser("issues", help="List or search repository issues")
    issues.add_argument("repository")
    issues.add_argument("--keyword", default="")
    issues.add_argument("--state", choices=["open", "closed", "all"], default="open")
    issues.add_argument("--label", action="append", default=[])
    for command in (repos, issues):
        command.add_argument("--limit", type=int, default=20, help="1 to 1000")
    evidence = commands.add_parser("evidence", help="Export classifier JSON or detailed evidence")
    evidence.add_argument("target", help="GitHub issue URL or repository")
    evidence.add_argument("number", nargs="?", type=int)
    evidence.add_argument("--raw", action="store_true")
    evidence.add_argument("--output", help="Write JSON to a file instead of stdout")
    args = parser.parse_args(argv)

    client = GitHubClient()
    try:
        if args.command == "repos":
            result = search_repositories(client, args.keyword, args.language, args.limit)
        elif args.command == "issues":
            result = search_issues(client, args.repository, args.keyword, args.state,
                                   args.label, args.limit)
        else:
            raw = collect_evidence(client, *parse_issue(args.target, args.number))
            result = raw if args.raw else to_classifier_evidence(raw)
            if args.output:
                write_evidence(result, args.output)
                print(result["retrieval_status"], file=sys.stderr)
                return int(result["retrieval_status"] != "complete")
        print(json.dumps(result, indent=2))
        return int(result.get("retrieval_status", "complete") != "complete")
    except GitHubRateLimitError:
        parser.error("GitHub rate limit reached. Wait for the limit to reset.")
    except httpx.HTTPStatusError as error:
        parser.error(f"GitHub returned HTTP {error.response.status_code}")
    except httpx.HTTPError:
        parser.error("GitHub request failed")
    except OSError:
        parser.error("Cannot write output")
    except (ValueError, KeyError, TypeError, AttributeError):
        parser.error("Invalid input, non-public repository or unexpected GitHub response")
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
