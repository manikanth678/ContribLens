# ContribLens

ContribLens (ClaimTrace) searches public GitHub repositories and issues, collects evidence, and explains what it found. Run commands from the repository root.

## Classification

| State | What the evidence supports | What to do |
|---|---|---|
| **Green** | The checked sources are complete and fresh. No current assignment or competing work was observed. | Check the latest discussion and coordinate before starting. |
| **Yellow** | A contributor expressed interest, a maintainer requested clarification, triage is pending, or a PR's relevance or outcome needs checking. | Ask about scope, ownership or the unresolved decision. |
| **Red** | The issue is closed or assigned, a maintainer reported committed work, an open PR clearly targets the issue, or GitHub links a merged PR. | Check what is already covered before duplicating work. |
| **Gray** | Retrieval is incomplete, the input is inconsistent, the saved capture is too old, or there is insufficient recent activity. | Refresh the evidence or ask a maintainer. |

These are observations at a point in time. Green cannot establish that an issue is unclaimed or predict whether a PR will be accepted. See the [evidence contract and precedence rules](docs/evidence_schema.md) and the [PR #4 investigation and replay](benchmarks/PR4_REVIEW.md).

## Setup

Use Python 3.12. In PowerShell, create the environment once and activate it in each new shell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If activation is unavailable, substitute `.\.venv\Scripts\python.exe` for `python`. The CLI reads the optional `GITHUB_TOKEN` environment variable or a local ignored `.env` file. To configure the file, set `GITHUB_TOKEN` to a read-only token limited to public repositories. Keep the value out of commands, logs and version control.

Anonymous runs use REST only. Search still works, but investigations return Gray without authenticated coverage of GitHub's PR links. Read access to public issues, pull requests and discussions enables the GraphQL checks. Never print the token, put it in a URL or include it in a snapshot.

### Windows Command Prompt

Run from the repository root. Skip the first command if the Python 3.12 environment already exists.

```bat
py -3.12 -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
python -m compileall -q api backend cli engine benchmarks scripts tests
git diff --check
```

The tests run offline. For a separate live CLI check against GitHub, run `python -m cli investigate "https://github.com/google/langextract/issues/709" --json` and then `echo %ERRORLEVEL%`. Live results change as contributors update issues.

## Investigation API

Run `python -m api` from the repository root. The local server listens at `http://127.0.0.1:8000`. Set a read-only, public-only `GITHUB_TOKEN` in the **server process environment** before startup to enable investigations. The API does not load `.env` or accept browser credentials for GitHub.

- `GET /health` checks liveness. `GET /ready` checks local configuration. Neither contacts GitHub.
- `POST /v1/investigate` accepts `{"url":"https://github.com/owner/repo/issues/123"}` as JSON. Read `result.status`, `result.retrieval_status` and `result.fetched_at` together. Partial evidence always returns Gray.
- `GET /openapi.json` serves the [OpenAPI contract](docs/openapi.json). See the [integration guide](docs/investigation_api.md) for examples, errors, cache freshness and operating limits.

## Investigation dashboard

Use the [dashboard guide](docs/dashboard.md) for Windows CMD setup, screenshots, tests and an offline demo. The demo runs the real API and classifier against synthetic GitHub responses. After installing the Python requirements and running `npm --prefix frontend ci --ignore-scripts` with Node.js 24, open two terminals at the repository root:

1. Run `.venv\Scripts\python.exe -m frontend.tests.offline_api`.
2. Run `npm --prefix frontend run demo` and open `http://127.0.0.1:5174`. Try `https://github.com/acme/widget/issues/24` in the form.

For the regular local API, pair `python -m api` with `npm --prefix frontend run dev` at `http://127.0.0.1:5173`. Only the API process needs GitHub access. Never paste a token into the dashboard.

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

Evidence commands exit with 0 for complete and 1 for partial or failed, preserving available evidence and reporting failures in `errors`. Usage and file errors exit with 2. Only consume a file after a successful command. An unsuccessful write may leave an older file in place. Regenerate legacy snapshots that lack required fields.

## Classifier integration

Run the existing investigation CLI for a human-readable report or add `--json` for the classifier result.

```powershell
python -m cli investigate https://github.com/httpie/cli/issues/1627
python -m cli investigate https://github.com/pallets/flask/issues/6192 --json
```

To inspect a saved classifier-format file offline, optionally fix the clock with a timezone-aware timestamp:

```powershell
python -m cli.classify_file benchmarks/cases/green_available.json --now 2026-12-20T00:00:00Z
python -m cli.classify_file benchmarks/cases/gray_stale.json --now 2026-12-20T00:00:00Z --json
```

The two classification CLIs exit 0 for completed classifications (including valid stale Gray), 1 for input/read or execution errors, and 2 for incomplete or invalid evidence or argument syntax. Check `status` even on exit 0. With `--json`, stdout contains only the five-field result; stderr carries failure diagnostics. Keep the input envelope for exact retrieval status, scope and timestamps.

```python
from backend.retriever import retrieve_evidence
from engine.classifier import classify_if_complete

evidence = retrieve_evidence("pallets/flask", 6192)
result = classify_if_complete(evidence)
```

The retriever preserves the [required evidence fields](docs/evidence_schema.md) and adds repository, collection time, discovery scope, PR provenance and reviews. Use the repository name alongside the PR number when matching reviews. Only GitHub-verified links populate `linked_issue`. A link alone does not prove a fix. Treat all GitHub text as untrusted data.

If the issue cannot be retrieved, the retriever returns `failed` with a null issue and source errors. Incomplete collections retain usable public records and return `partial`. The engine guard returns Gray in both cases. Inspect `evidence["errors"]` for diagnostics. The low-level `classify_issue` can retain a Red or Yellow signal from a partial input for analysis; use `classify_if_complete` for decisions. The separate `backend.contract.classify_if_complete(evidence, classifier)` helper validates the eight-key export format and raises `IncompleteEvidenceError` on contract failure.

## Scope and limits

- [GitHub REST search](https://docs.github.com/en/rest/search/search) excludes PRs from issue results. Repository visibility is checked before issue or PR retrieval and cached for one investigation. Redirects are rejected. Use the canonical repository name.
- [Issue links](https://docs.github.com/en/graphql/reference/issues#issue), [timeline cross-references](https://docs.github.com/en/rest/issues/timeline), body and [comment](https://docs.github.com/en/rest/issues/comments) mentions supply PR candidates. Explicit GitHub PR URLs, `#123` and `owner/repo#123` are supported. References can be incidental or absent. No repository-wide PR scan runs.
- Shorthand can also refer to an issue or discussion. If a secondary issue lookup returns 404, the collector can resolve it as a discussion only when authenticated GraphQL confirms the public repository, number and canonical URL. Unresolved references leave the investigation incomplete. The fallback never applies to the root issue or a known PR.
- Public timeline requests omit credentials because token permissions can change which cross-references are visible. They share the anonymous REST quota for the originating IP. If that quota is exhausted, retry after reset. GraphQL still requires authentication. A complete result covers the checked sources only.
- Up to 20 distinct candidates are inspected, with [submitted reviews](https://docs.github.com/en/rest/pulls/reviews) for each retrieved PR. Raw timeline events omit nested source payloads to avoid exposing private references. The default is 10 pages per collection at 100 records per page. Configure `GitHubClient(max_pages=...)` from 1 to 100. Truncation marks evidence partial. Earlier pages survive a later request failure.
- Requests use a 15-second HTTPX timeout and at most three attempts for transient failures. A 180-second investigation budget limits new requests and retries. Primary [rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) pause the affected quota; secondary limits pause the client across sources. Retry after reset.
- English-language rules inspect the issue body and comments. They can miss indirect offers, edits, other languages and off-platform work. GitHub association is a proxy for authority. Recheck important decisions with maintainers.

## Offline checks

```powershell
python -m pytest -v
python -m compileall -q api backend cli engine benchmarks scripts tests
python -m pip check
git diff --check
git status --short
```

The test suite uses mocked clients and transports. It needs neither credentials nor network access.

## Reproducible classifier evaluation

Use Python 3.12. Start with the 13 controlled cases. For the last two commands, `evaluation-output/run1` must already contain a trusted report and its `snapshots/` directory. Use an unused destination each time.

```bat
python -m benchmarks.evaluate --fixtures --output-dir evaluation-output/controlled
python -m benchmarks.evaluate --real --dataset benchmarks/real_dataset_dev.json --replay evaluation-output/run1 --output-dir evaluation-output/dev
python -m benchmarks.evaluate --fixtures --real --replay evaluation-output/run1 --output-dir evaluation-output/replay
```

Without mode flags the evaluator runs the synthetic fixtures at `2026-12-20T00:00:00Z`. `--replay` stays offline even with a missing section, corrupt snapshot or quota options. Both cohorts use one copy of the source report. Replay checks the dataset, case metadata, snapshot hashes and fixture contents, then uses each original classification clock. Both original and sanitized snapshot digests are recorded. Check the source report digest against trusted provenance separately.

The 2026-12-29 v1 catalog contains 100 frozen candidate labels across 40 repositories. The loader checks original rows, labels, class counts, IDs, repository grouping and the manifest. Refine rules on `real_dataset_dev.json` only. The 75 development and 25 holdout cases share no repository, but the holdout has been exposed. Its score is descriptive. Use a new, independently labeled, repository-disjoint blind set before making generalization claims.

A custom JSON array accepts `url`, `expected_status`, `scenario`, `notes` and optional `case_id` and `label_status`. Missing IDs derive from the canonical URL. Document any label proposals separately with an observation time, evidence and review rationale. Preserve prior labels for comparisons.

**Live operations:** `--real` without `--replay` can contact GitHub. Run a full collection only after team review. The manual workflow uses `--fixtures --real --max-wait 3700` and read-only permissions. `--resume` can fetch failed or unfinished cases, so it can mix observation times. `--delay` spaces issues; a positive `--max-wait` budgets proactive anonymous timeline quota waits. Actual rate limits can still stop collection.

Reports use `evaluation_report.json`, `evaluation_report.md` and `snapshots/<case_id>.json`. The JSON includes dataset, source and snapshot hashes, Git revision, dirty state, pending merge parents, UTC clocks and configuration. The manual workflow attempts to upload only those paths on success or failure. Snapshots contain filtered public text. If filtering would turn a non-Green decision into Green, the evaluator saves a partial snapshot and abstains. Redaction is best effort; inspect before sharing and keep generated output out of version control.

An incomplete evaluation or controlled-fixture mismatch exits 1, and an interrupt exits 130. Real candidate-label disagreements alone allow exit 0.

- End-to-end agreement uses every scheduled row, including failures and missing predictions. The missing-issue control requires one root `issue / HTTPStatusError / 404`, a null issue, empty collections and discovery scope, a valid capture time and a Gray prediction. A repository preflight, secondary reference or ordinary stale case cannot earn this credit.
- Complete agreement and coverage use valid complete evidence, excluding controls. Classifier exceptions keep valid retrieved cases in this denominator and earn no credit. Controlled expectations are separate from human adjudication.
- The legacy evaluator's independent-review subset accepts `label_status` of `verified` or `adjudicated`, `verification_status: "independent_human"`, a review ID (`review_id`) and an aware `reviewed_at` timestamp no later than classification. The bundled data has none; an empty denominator is `null`. This single-review convention is insufficient for the two-person blind study.
- The JSON `accuracy` field in each ordinary cohort measures credited agreement with its labels. Confusion matrices show actual predictions. Per-class errors include uncredited cases. False-available rate uses labeled non-Green cases as its denominator; Green precision uses all Green predictions.
- New reports identify live retrieval, mixed resume or offline replay and the source of labels. They include credited per-class precision, recall, F1, four-class macro-F1 and descriptive Wilson intervals. See the [Phase 2B audit](benchmarks/blind/AUDIT.md) for the historical denominators and failure evidence.

## Independent annotation and blind evaluation

The [blind-v2 plan](benchmarks/blind/plan.json) targets 100 public issues across at least 25 repositories outside v1. It is a sampling design. No new cases or human decisions are bundled. The [custodian instructions](benchmarks/blind/README.md) cover selection, evidence freeze, two independent human reviews, reconciliation, label commitments, offline prediction, replay and one-time scoring.

```powershell
python -m benchmarks.blind --help
```

Only `benchmarks.blind capture` can contact GitHub in this workflow. It requires explicit approval and a limit of one to five issues. Keep all study files outside Git checkouts. Give reviewers only the frozen packet, including its [rubric](benchmarks/blind/RUBRIC.md) and blank [sheet format](benchmarks/blind/review_template.csv). Keep predictions away from reviewers and signed decisions away from the prediction worker. Never tune on this cohort.
