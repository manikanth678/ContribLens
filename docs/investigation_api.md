# ContribLens investigation API v1

Use the [OpenAPI 3.1 contract](openapi.json) to generate a client or inspect the same schema at `GET /openapi.json`. The only investigation operation is `POST /v1/investigate`. The two unversioned probes are safe to call without GitHub access.

## Run locally

From the repository root in PowerShell, set up Python 3.12 once:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

Start with `.\.venv\Scripts\python.exe -m api`. It binds one worker to `127.0.0.1:8000`. Without a token, `/health` and `/openapi.json` work; `/ready` and valid investigations return `503 not_ready` without calling GitHub.

For investigations, provide `GITHUB_TOKEN` to the **server** before startup. Use a read-only credential restricted to public repositories with access to issues, PRs and discussions. GitHub's verified links and discussion queries need authenticated GraphQL. The API reads the process environment once. Restart after rotating the credential. Keep it out of URLs, shell history, browser code, request bodies and checked-in files. The CLI's optional `.env` loading is unchanged.

If your environment does not already supply the token, this PowerShell example prompts without displaying it:

```powershell
$secret = Read-Host 'Read-only public GitHub token' -AsSecureString
try {
    $env:GITHUB_TOKEN = [System.Net.NetworkCredential]::new('', $secret).Password
    .\.venv\Scripts\python.exe -m api
} finally {
    Remove-Item Env:GITHUB_TOKEN -ErrorAction SilentlyContinue
    $secret.Dispose()
}
```

In a second shell:

```powershell
$base = 'http://127.0.0.1:8000'
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/ready"
```

`/health` returns `{"status":"ok"}`. `/ready` returns `{"status":"ready"}` when the local credential is configured. Neither probe verifies GitHub permissions, connectivity or remaining quota.

## Investigate one issue

This request contacts GitHub on a cache miss. Supply a public issue URL:

```powershell
$body = @{ url = 'https://github.com/pallets/flask/issues/6192' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$base/v1/investigate" -ContentType 'application/json' -Body $body |
    ConvertTo-Json -Depth 6
```

Send one UTF-8 JSON object, up to 1,024 bytes, with exactly one string field, `url`. Use the literal prefix `https://github.com/`, an `owner/repo` pair, `/issues/` and a positive decimal issue number up to 2,147,483,647 (GraphQL `Int`). Owner and repository matching is case-insensitive. Use the canonical URL without whitespace, credentials, port, trailing slash, query, fragment, encoded path components or leading zeroes. Pull request URLs, duplicate fields, extra fields, compressed input and endpoint query parameters are rejected.

Example exchange using **synthetic** data:

```http
POST /v1/investigate HTTP/1.1
Content-Type: application/json

{"url":"https://github.com/acme/widget/issues/23"}
```

```json
{
  "result": {
    "status": "green",
    "reasons": ["No current assignment or competing contribution was observed in the checked evidence."],
    "evidence_urls": ["https://github.com/acme/widget/issues/23"],
    "next_action": "Check the latest discussion and coordinate with maintainers before opening a PR.",
    "retrieval_status": "complete",
    "fetched_at": "2026-03-02T00:00:00Z",
    "cache": {"hit": false, "expires_at": "2026-03-02T00:01:00Z"}
  },
  "error": null
}
```

### Client integration

- Read the HTTP status and parse the envelope. On `200`, `result` is present and `error` is null. Display the lower-case `status` as Green, Yellow, Red or Gray. Follow the [existing decision rules](evidence_schema.md#decision-order-and-result).
- Show `reasons`, `next_action` and the original UTC `fetched_at` as the last check. Render text as plain text. Use `evidence_urls` for source links. The API omits raw issue bodies, comments, signals, timeline payloads, upstream messages and internal error sources.
- **Partial always means Gray**, even if an assignment or claim survived. A secondary 404 can come from resolving `#N` via the issues endpoint. Only a positively verified public discussion resolves that ambiguity. A partial report links only to the requested public issue. A complete report can also be Gray when activity is stale.
- A non-2xx application response contains `error.code`, a public `message` and `retry_after_seconds` (nullable). `result` is a Gray report when a safe capture exists, otherwise null. Clear any previous availability indication on error. Respect `Retry-After` and avoid automatic retry loops. Handle connection failures and non-JSON server or proxy errors separately.

For example, a `429` during a shared GitHub cooldown:

```json
{
  "result": null,
  "error": {
    "code": "github_rate_limited",
    "message": "GitHub's request limit has been reached.",
    "retry_after_seconds": 60
  }
}
```

| HTTP | Code | Client action |
|---|---|---|
| 400, 408, 413, 415, 422 | `invalid_json`, `request_timeout`, `body_too_large`, `unsupported_media_type`, `invalid_request` | Check the request format, size and URL. |
| 404 | `issue_unavailable` | Check the canonical public issue URL. Missing, restricted and PR roots share this response. |
| 404, 405 | `not_found`, `method_not_allowed` | Check the endpoint and HTTP method. |
| 429 | `rate_limited`, `github_rate_limited` | Wait at least the returned number of seconds. |
| 500, 502, 504 | `internal_error`, `upstream_error`, `upstream_timeout` | Treat the result as unavailable. Retry later; investigate persistent failures. |
| 503 | `not_ready`, `busy` | Check server configuration or wait for a free slot as indicated by `Retry-After`. |

## Architecture and limits

FastAPI uses the existing Pydantic 2 dependency to validate typed responses and generate OpenAPI. Uvicorn runs the ASGI app with no optional server extras. The [service](../api/service.py) runs synchronous GitHub work in a bounded number of worker threads. It calls the [existing retriever](../backend/retriever.py) and [guarded classifier](../engine/classifier.py). No database, external cache, queue, paid service or background scheduler is required.

- **Freshness:** Each process keeps up to 128 complete public reports in memory, evicting the least recently used. Keys use the normalized issue URL. The 16 KiB serialized report limit includes cache metadata. All source links must belong to the requested repository. Raw evidence, errors and partial or failed results are never cached. `cache.hit` indicates reuse; `expires_at` is null for uncached reports. Reuse lasts at most 60 seconds from capture and never renews `fetched_at`. There is no stale fallback. A hit does not recheck GitHub, so changes, including visibility changes, may take up to a minute to appear. An unavailable root, a failed repository visibility check (403, 404 or 410), or explicit restricted repository metadata in a cross-reference invalidates that repository's cache. Pending results that would expose its links are withheld. HTTP responses set `Cache-Control: no-store`.
- **Capacity:** Two concurrent investigations, one per normalized URL, with no waiting queue. Twelve new investigations per rolling minute across all callers. Cache hits consume no new GitHub calls. The supplied local server also limits concurrent connections/tasks to 32.
- **Deadlines:** Five seconds to read the request body, then a 20-second wait for the investigation. GitHub calls have a five-second per-phase timeout, a 16-second investigation budget for requests and streamed data, and up to three attempts for transient failures. On timeout, cancellation or client disconnect, the worker stops starting new GitHub requests. A synchronous call already in progress retains its slot until it finishes and cannot populate the cache.
- **Retrieval:** Up to three 100-item pages per collection, 20 distinct PR candidates, 40 outbound attempts and 8 MiB of response bodies per investigation. Exhaustion prevents complete retrieval. Excess rows in oversized REST pages or GraphQL link results cannot trigger further requests. The client constructs requests to `https://api.github.com` from validated identifiers. It checks repository visibility, rejects redirects, validates pagination and ignores environment proxies and incoming credentials. Public timeline calls omit authentication and use GitHub's shared anonymous IP quota.
- **Cooldowns:** When GitHub reports an exhausted quota or rate limit, the process pauses new lookups across resources. A limit reported in the headers takes effect while the body is still arriving, including during short retries. The `429` header and body reflect the longest remaining wait, rounded up to whole seconds and capped at one day, with a 60-second fallback. Healthy cached reports and probes remain available.
- **Deployment boundary:** This is a local, single-worker service. It has no end-user authentication or cross-origin browser permission. Use a same-origin development proxy for a separate frontend. Before public exposure, add TLS, access control and per-client abuse protection at a trusted edge. Keep access logs and request tracing off or redact sensitive fields. Multiple workers or replicas need coordinated quotas and cache invalidation.

## Verify and refresh the contract

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/api
.\.venv\Scripts\python.exe -m scripts.export_openapi
.\.venv\Scripts\python.exe -m pytest -q
```

The generated contract and the live schema must match. Tests use in-memory ASGI requests and mocked GitHub transports. They require no credentials or external API calls.
