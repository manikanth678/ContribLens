# ClaimTrace Evidence Schema

Version: 0.1 core contract, with additive collector metadata.

Every payload passed to `engine.classifier.classify_if_complete(evidence)` MUST be a JSON object
with these **top-level keys**:

| Key | Type | Required | Notes |
|---|---|---|---|
| `issue` | object or null | yes | Null on failed lookup. Only the guard accepts this failure envelope. |
| `comments` | array | yes | May be empty |
| `pull_requests` | array | yes | May be empty |
| `retrieval_status` | string | yes | `"complete"`, `"partial"`, or `"failed"` |
| `errors` | array | yes | List of strings (or error objects). `[]` on success |

The core shape supports the original controlled fixtures. Only use a trusted producer's `complete` assertion: the five keys alone cannot establish which GitHub sources were queried. For live decisions prefer `backend.retriever.retrieve_evidence` and then `engine.classifier.classify_if_complete`.

## Collector metadata

| Key | Meaning |
|---|---|
| `repository` | `owner`, `name` and `full_name` in the live/file export. Identity must match the issue URL. The benchmark retains the canonical URL instead of copying this object. |
| `fetched_at` | UTC capture time, required on the rich collector path and the compact export. Capture time bounds the observations and never refreshes old issue activity. |
| `pr_discovery_scope` | Successful discovery sources. A complete rich capture has exactly `verified_links`, `timeline_cross_references`, `issue_body`, `comments`, once each. An [error resolving a reference](#errors) can still make retrieval partial even when all four sources were searched. |
| `reviews` | Submitted reviews, required for the rich collector and file export; `[]` is valid. |
| `verified_discussions` | Optional canonical URLs for positively resolved public discussion numbers. These URLs explain excluded references. The discussion threads themselves are outside the search scope. |

Only public GitHub records are in scope. Use canonical HTTPS URLs without query strings or user information. Match owner/repository names case-insensitively, and match the positive integer number and record type exactly. Keep all timestamps timezone-aware. Events must fall within five minutes of the earlier of the capture and classification clocks, or before that boundary. The two clock allowances do not accumulate.

## `issue`

| Key | Type | Notes |
|---|---|---|
| `number` | int | GitHub issue number |
| `title` | nonempty string | |
| `body` | string or null | GitHub can return null for an empty description. |
| `state` | `"open"` \| `"closed"` | |
| `author` | string | GitHub login |
| `author_association` | string | Required on the live collector path and in the compact export. A legacy fixture without a role receives no maintainer authority. |
| `labels` | array of nonempty strings | Required on both collector paths. Current triage or clarification labels can support Yellow. |
| `created_at` | ISO-8601 UTC | e.g. `2026-12-10T10:00:00Z` |
| `updated_at` | ISO-8601 UTC | |
| `closed_at` | ISO-8601 UTC \| null | Optional |
| `html_url` | string | `https://github.com/{owner}/{repo}/issues/{number}` |
| `assignees` | array of strings | GitHub logins |

## `comments[i]`

| Key | Type |
|---|---|
| `author` | string |
| `author_association` | GitHub role string |
| `body` | string |
| `created_at` | ISO-8601 UTC |
| `updated_at` | ISO-8601 timestamp required in rich captures; omitted from compact exports |
| `id` | Positive integer required in both collector formats; optional in the core contract |
| `html_url` | Unique issue URL plus `#issuecomment-{id}` |

`OWNER`, `MEMBER` and `COLLABORATOR` are treated as maintainer associations. `CONTRIBUTOR`, `FIRST_TIMER`, `FIRST_TIME_CONTRIBUTOR`, `MANNEQUIN` and `NONE` receive no special authority. This is a role heuristic. An automated triage comment alone does not confer maintainer authority.

## `pull_requests[i]`

| Key | Type |
|---|---|
| `number` | int |
| `title` | string |
| `body` | string or null |
| `state` | `"open"` \| `"closed"` |
| `merged` | bool |
| `merged_at` | ISO-8601 UTC \| null |
| `author` | string |
| `linked_issue` | int \| null |
| `html_url` | Unique `https://github.com/{owner}/{repo}/pull/{number}` |

Both collector formats require `created_at` and `updated_at`. Rich captures also require `repository`, `relationship`, `sources` and `draft`. A verified link uses `relationship: "verified_link"` and the target issue number in `linked_issue`. The other relationships (`cross_reference`, `pr_url`, `number_reference`) describe discovery. A bare `#N` belongs to the **PR's** repository. An explicit `owner/repo#N` or canonical issue URL can refer across repositories. Merged PRs must be closed with a valid `merged_at`; unmerged PRs have `merged_at: null`.

## `reviews[i]`

The canonical PR URL plus `#pullrequestreview-{id}`, integer `pull_request`, `author`, submitted `state` and `submitted_at` identify a review. Match the PR by repository and number together. When present, `repository` and `id` must also match the URL. States are `APPROVED`, `CHANGES_REQUESTED`, `COMMENTED` or `DISMISSED`. Pending reviews are excluded. Duplicate review URLs are invalid. Benchmark snapshots omit review bodies.

## `retrieval_status`

- `"complete"` covers the issue, comments, public timeline, verified link query, discovered PR details and submitted reviews. Discovery is bounded to references and verified links.
- `"partial"` preserves usable evidence when any required source fails, returns malformed data or reaches a limit. The guard returns `gray` even when a strong signal survives.
- `"failed"` means the root issue was unavailable or unusable. Pass the envelope to the guard, which returns `gray` without requiring a fabricated issue.

The bounded collector checks a public repository before fetching its resources. Public timeline reads are anonymous. GraphQL verifies the root issue URL, linked PR connection and public visibility. Only an authenticated 404 on the exact secondary `GET /repos/{owner}/{repo}/issues/{number}` request for ambiguous shorthand can trigger a discussion lookup. The GraphQL result must be error-free and confirm the public repository, number and canonical discussion URL. A malformed `errors` field cannot establish coverage. Known PR failures, root failures, missing visibility, duplicate page relations or timeline events, truncated pages and ambiguous lookups remain failures.

`backend.contract.to_classifier_evidence` preserves the original eight-key export: the five core keys plus `repository`, `reviews` and `fetched_at`. It omits issue `closed_at`, comment edits, discovery scope and expanded PR provenance. A capture retaining those rich fields must retain discovery scope. Where the file cannot establish edit order, retain the earlier claim. A discovered open PR with unclear scope still warrants caution. Use rich evidence when comparing decisions across interfaces.

## `errors`

Retrieval errors carry a source, error class or code and optional HTTP status. For example, `[{"source":"comments","error":"HTTPStatusError","status":404}]`. Legacy string errors are accepted. Successful retrieval has an empty error array.

`pull_request` identifies the discovery stage. For example, a bare `#N` in the issue body can produce `pull_request:issue_body` when `GET /repos/{owner}/{repo}/issues/{N}` fails before any PR request. [Benchmark snapshots](../benchmarks/snapshots.py) strip the source suffix. A saved `pull_request` 404 alone cannot identify the endpoint or establish that a PR existed. If the secondary reference remains unresolved, retrieval stays `partial` and the guard returns Gray. Only a failed root lookup can qualify for the benchmark's missing-issue control.

## Decision order and result

The guarded entry point returns `status`, `reasons`, `next_action`, `evidence_urls` and `signals`. Preserve the input envelope alongside this result to retain original scope, errors and capture time. Signals contain `kind`, `source`, `author`, a bounded explanation in `text`, `url`, `created_at` and optional `extra` provenance. A PR signal's `extra.attribution` distinguishes `verified`, `targeted`, `mention` and `possible`. Read the final status together with the attribution; a mention is cautionary.

1. Failed, partial or invalid inputs return Gray. An expired saved capture also returns Gray. Partial records can retain signals for inspection.
2. Closure, assignment, a verified open or merged PR, an explicitly targeted open PR or committed maintainer work supports Red. A merge link does not establish that every requested change was implemented.
3. Contributor claims, conditional or prepared offers in the issue or comments, maintainer holds, unresolved triage and ambiguous PR evidence support Yellow. A linked closed-unmerged PR is cautionary.
4. Without a stronger signal, issue or comment activity older than 90 days returns Gray. Exactly 90 days is within the default window. Unrelated PR activity cannot make an issue fresh.
5. Otherwise return Green, limited to what was observable at collection time. Recheck before starting.

Comments are processed by creation time with the numeric comment anchor as a tie breaker. Only a clear withdrawal by the same identifiable author can remove a claim. A maintainer can release their own hold. A later edit may renew a claim, and issue activity supplies only an upper bound on body edits. The original and release URLs remain traceable. A release cannot clear an assignment, closure, PR, current triage label or someone else's claim. The raw `classify_issue` API retains its legacy signal priorities on partial inputs; use the guard in user-facing code.
