# ClaimTrace Evidence Schema

Version: 0.1 (Phase 3 contract with Person A / retriever)

Every payload passed to `engine.classify_issue(evidence)` MUST be a JSON object
with these **top-level keys**:

| Key | Type | Required | Notes |
|---|---|---|---|
| `issue` | object | yes | The issue being classified |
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

- `"complete"` – all data fetched, classification is authoritative.
- `"partial"` – some data missing; classifier returns `gray` if no strong signal.
- `"failed"` – retrieval failed; classifier returns `gray` immediately.

## `errors`

Array of strings describing non-fatal retrieval problems (empty on success).
E.g. `["HTTP 404 fetching comments for issue 101"]`.
