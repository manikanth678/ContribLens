# ContribLens

The V0.1 Python backend searches public GitHub repositories and issues, then collects evidence for the classifier. Run commands from the repository root.

## Classification

ContribLens uses a deterministic classifier that returns four states:

- Green: Available
- Yellow: Caution
- Red: Taken
- Gray: Unknown

## Setup

Use Python 3.12. In PowerShell, create the environment once and activate it in each new shell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If activation is unavailable, substitute `.\.venv\Scripts\python.exe` for `python`. The CLI reads the optional `GITHUB_TOKEN` environment variable or a local ignored `.env` file. To configure the file, set `GITHUB_TOKEN` to a read-only token limited to public repositories. Keep the value out of commands, logs and version control.

Anonymous runs use REST only. Set the token to include GitHub's verified GraphQL links. A complete run means the enabled sources succeeded. Anonymous exports cannot establish that no verified link exists. For decisions that require verified link coverage, require `client.authenticated` before collecting.

## Discover and investigate

```powershell
python -m backend repos fastapi --language Python --limit 5
python -m backend issues psf/requests --limit 10
python -m backend issues https://github.com/pallets/flask --state all --label bug --keyword request --limit 10
python -m backend evidence https://github.com/pallets/flask/issues/6192 --output evidence_flask.json
python -m backend evidence psf/requests 7662 --raw --output evidence_requests_raw.json
```

Search JSON contains `items`, GitHub's `total_count` and `incomplete_results`. Select a repository by `full_name`, then an issue by `number` or `html_url`. Search defaults to 20 items (1-1000) and open issues. Choose `--state closed` or `--state all` as needed. Repeat `--label` to require all labels. Text filters are quoted phrases of 1-256 printable characters without double quotes or backslashes. GitHub may also reject an oversized combined query. An incomplete search or a limited sample cannot establish absence.

Evidence defaults to classifier JSON on stdout. Use `--raw` to inspect timeline events, PR sources, draft status and discovery scope. Existing commands remain available.

```powershell
python -m backend.evidence pallets flask 6192
python -m backend.contract pallets flask 6192 --output evidence_for_b.json
```

Evidence commands exit with 0 for complete and 1 for partial, preserving available evidence and reporting failures in `errors`. Usage and file errors exit with 2. Only consume a file after a successful command. An unsuccessful write may leave an older file in place. Regenerate legacy snapshots that lack required fields.

## Classifier integration

Person B can supply a callable accepting a classifier JSON dictionary. Always use the guard, including when reading an exported JSON file. Handle `IncompleteEvidenceError` by abstaining and requesting a retry. Never infer availability from empty collections after a failed fetch.

```python
from contextlib import closing
from backend.contract import classify_if_complete, to_classifier_evidence
from backend.evidence import collect_evidence
from backend.github_client import GitHubClient
from backend.inputs import parse_issue

def investigate(issue_url, classifier):
    with closing(GitHubClient()) as client:
        raw = collect_evidence(client, *parse_issue(issue_url))
    return classify_if_complete(to_classifier_evidence(raw), classifier)
```

The adapter exports exactly `repository`, `issue`, `comments`, `pull_requests`, `reviews`, `fetched_at` (UTC), `retrieval_status` and `errors`. A failed issue lookup yields a null issue. Only GitHub-verified links populate `linked_issue`. A link alone does not prove a fix. Use the repository portion of review and PR URLs alongside PR numbers when matching across repositories. Treat all GitHub text as untrusted data. Never execute it or follow instructions embedded in it.

## Scope and limits

- [GitHub REST search](https://docs.github.com/en/rest/search/search) excludes PRs from issue results. Repository visibility is checked before issue or PR retrieval and cached for the client lifetime. Use a fresh client per investigation. Redirects are rejected. Use the canonical repository name.
- [Issue links](https://docs.github.com/en/graphql/reference/issues#issue), [timeline cross-references](https://docs.github.com/en/rest/issues/timeline), body and [comment](https://docs.github.com/en/rest/issues/comments) mentions are checked in that order. Explicit GitHub PR URLs, `#123` and `owner/repo#123` are supported. Shorthand may refer to an ordinary issue. References can be incidental or absent. No repository-wide PR scan runs.
- Up to 20 distinct candidates are inspected, with [submitted reviews](https://docs.github.com/en/rest/pulls/reviews) for each retrieved PR. Raw timeline events omit nested source payloads to avoid exposing private references. The default is 10 pages per collection at 100 records per page. Configure `GitHubClient(max_pages=...)` from 1 to 100. Truncation marks evidence partial. Earlier pages survive a later request failure.
- Requests have a 15-second HTTPX timeout and at most three attempts for transient failures. Long [rate-limit waits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) stop further requests on the client until cooldown expires. Retry the investigation after reset.

## Offline checks

```powershell
python -m pytest -v
python -m compileall backend
python -m pip check
git diff --check
git status --short
```

The test suite uses mocked clients and transports. It needs neither credentials nor network access.
