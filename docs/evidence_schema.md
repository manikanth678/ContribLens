# ClaimTrace Evidence Schema

Version: 0.1 (Phase 3 contract with Person A / retriever)

Every payload passed to `engine.classifier.classify_if_complete(evidence)` MUST be a JSON object
with these **top-level keys**:

| Key | Type | Required | Notes |
|---|---|---|---|
| `issue` | object or null | yes | Null on failed lookup. Only the guard accepts this failure envelope. |
| `comments` | array | yes | May be empty |
| `pull_requests` | array | yes | May be empty |
| `retrieval_status` | string | yes | `"complete"`, `"partial"`, or `"failed"` |
| `errors` | array | yes | List of strings (or error objects). `[]` on success |

## `issue`

| Key | Type | Notes |
|---|---|---|
| `number` | int | GitHub issue number |
| `title` | string | |
| `body` | string | May be empty string |
| `state` | `"open"` \| `"closed"` | |
| `author` | string | GitHub login |
| `created_at` | ISO-8601 UTC | e.g. `2026-12-10T10:00:00Z` |
| `updated_at` | ISO-8601 UTC | |
| `closed_at` | ISO-8601 UTC \| null | Optional |
| `html_url` | string | |
| `assignees` | array of strings | GitHub logins |

## `comments[i]`

| Key | Type |
|---|---|
| `author` | string |
| `author_association` | string (`OWNER`, `MEMBER`, `COLLABORATOR`, `CONTRIBUTOR`, `NONE`) |
| `body` | string |
| `created_at` | ISO-8601 UTC |
| `html_url` | string |

## `pull_requests[i]`

| Key | Type |
|---|---|
| `number` | int |
| `title` | string |
| `body` | string |
| `state` | `"open"` \| `"closed"` |
| `merged` | bool |
| `merged_at` | ISO-8601 UTC \| null |
| `author` | string |
| `linked_issue` | int \| null |
| `html_url` | string |

## `retrieval_status`

- `"complete"` covers the issue, comments, public timeline, verified link query, discovered PR details and submitted reviews. Discovery is bounded to references and verified links.
- `"partial"` preserves usable evidence when any required source fails, returns malformed data or reaches a limit. The guard returns `gray` even when a strong signal survives.
- `"failed"` means the root issue was unavailable or unusable. Pass the envelope to the guard, which returns `gray` without requiring a fabricated issue.

The live retriever adds `pr_discovery_scope` for successfully checked sources, plus repository, review, timestamp and PR provenance fields. The eight-key file export retains its existing layout. Match reviews by repository and PR number together. Only verified links populate `linked_issue`. A bare number in another repository belongs to that repository. A merged PR needs an explicit link before it can support an already-fixed recommendation.

## `errors`

Retrieval errors carry a source, error class or code and optional HTTP status. For example, `[{"source":"comments","error":"HTTPStatusError","status":404}]`. Legacy string errors are accepted. Successful retrieval has an empty error array.
