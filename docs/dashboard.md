# Investigate a GitHub issue

Paste a public issue URL and select **Investigate**. Read the status together with the retrieval state, UTC check time and reasons. Open a source to verify the context before following the suggested action. **Green means no competing activity was observed in the checked sources. Availability is never guaranteed.**

| Viewport | Start | Synthetic Yellow report |
| --- | --- | --- |
| Desktop · 1440 × 900 | [Form and status guide](dashboard/desktop.png) | [Evidence and sources](dashboard/desktop-result.png) |
| Tablet · 768 × 1024 | [Form and status guide](dashboard/tablet.png) | [Evidence and sources](dashboard/tablet-result.png) |
| Mobile · 390 × 844 | [Form and status guide](dashboard/mobile.png) | [Evidence and sources](dashboard/mobile-result.png) |

These are full-page captures. The example reports come from the offline server below. Their links illustrate the API's URL format and can open GitHub if followed.

## Windows Command Prompt

Use Python 3.12 and Node.js 24 with npm. Run each block from the repository root. The first installation needs access to the package registries.

```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m pip check
npm --prefix frontend ci --ignore-scripts
```

### Review offline

In the first CMD window:

```bat
.venv\Scripts\python.exe -m frontend.tests.offline_api
```

In a second CMD window:

```bat
npm --prefix frontend run demo
```

Open `http://127.0.0.1:5174`. Look for **Synthetic demo** beside the input. Paste `https://github.com/acme/widget/issues/24` into the dashboard. Change just the number to try these cases:

| Number | Input to the collector | Expected report |
| --- | --- | --- |
| 23 | Recent activity, no observed competing work | Green, complete. Run again within a minute to see the original check time on a cache hit. |
| 24 | A contributor offer and a PR reference with unclear scope | Yellow, complete. The issue, comment and PR are linked. |
| 25 | A withdrawn offer, an assignment and a verified open PR | Red, complete. Withdrawing the offer leaves the assignment and PR in place. |
| 26 | Old issue activity | Gray, complete. The reason gives the age of the evidence. |
| 27 | An assignment and an incomplete comment collection | Gray, partial. Only the root issue can be cited. |
| 28 | Unavailable root | Gray, failed. No source links. Earlier cached reports from this repository are invalidated. |

The [offline server](../frontend/tests/offline_api.py) uses the API suite's in-memory GitHub transport, test-only configuration and a loopback network guard. It runs on port 8123. The real collector, classifier, time limits, shared quota and cache run unchanged. No GitHub account is required. Stop both processes with **Ctrl+C** before running browser tests.

### Regular local API

Use these commands in separate CMD windows in place of the demo pair:

```bat
.venv\Scripts\python.exe -m api
```

```bat
npm --prefix frontend run dev
```

Open `http://127.0.0.1:5173`. The API listens at `http://127.0.0.1:8000`. With no server credential, `/health` works and submitting a valid URL returns **API setup required** without a GitHub call. An authorized, configured server can contact GitHub on a cache miss. See the [API setup and operating limits](investigation_api.md) before using it. Keep `GITHUB_TOKEN` exclusively in the server process. Never put it in frontend environment variables, URLs, form data or logs.

For a local build check, use `npm --prefix frontend run build` and then `npm --prefix frontend run preview`. The preview at `http://127.0.0.1:4173` also expects the regular API on port 8000. The development and preview servers bind to loopback. Public deployment would need a separate security review and a same-origin reverse proxy.

## How a check works

1. The React form validates a canonical, unmodified `https://github.com/owner/repo/issues/123` URL. It rejects credentials, pull request URLs, whitespace, queries, fragments and numbers outside 1–2147483647. A repository name resembling a GitHub credential can also be rejected by the same precaution used at the API's public response boundary.
2. The browser sends only `{"url":"…"}` to `POST /v1/investigate`. Vite proxies that exact route to the local API. The browser omits cookies and referrers, rejects redirects and keeps the URL, report and theme choice in memory. The build uses local assets and exposes no environment variable prefix. There is no browser-side GitHub API call, telemetry, account or AI service.
3. FastAPI validates the request, applies its limits and runs the existing retriever and guarded classifier. The browser checks the HTTP status and validates the [v1 response](openapi.json) before displaying anything. An incomplete report must be uncached and Gray. A partial report can link only to the requested issue. A failed report has no source links. A mismatched root, unsafe URL, inconsistent decision or malformed response clears the old result.
4. The report displays the server's reasons and `next_action` as plain text. The repository and number come from the submitted URL. Assignment and claim details appear when included in the reasons. Link type and record ID come from `evidence_urls`. Additional reasons and sources can be expanded. The four statuses use text and different icons as well as color.
5. Each submission holds a lock until completion or a 30-second browser deadline. The API allows five seconds for the body and twenty seconds for investigation. Retry is manual. Throttling and busy responses honor the longer of `Retry-After` and `retry_after_seconds`, including across URL edits. A 429 with no usable hint waits 60 seconds.

**Reading the limits.** Complete retrieval describes the bounded sources searched. The classifier can still return Gray for stale activity. The report preserves the server's explanation; the browser does not apply its own activity threshold. Cached results retain the original `fetched_at` and may be reused for up to a minute. An error with no safe capture displays only the problem and retry controls.

The API omits the issue title, raw comments, signal list, structured assignment history and timeline. The source count measures citations; an issue can have many more comments or PRs. Off-platform work, unlinked PRs, edits, indirect claims and non-English text can escape detection. See the [evidence rules](evidence_schema.md).

**Accessibility.** Tab to the skip link or the URL input. Enter submits. The clear button returns focus to the field. The appearance control uses native radio buttons; use arrow keys to change Light, Dark or System. System follows the OS. Escape closes help. Loading and result changes are announced, the retry timer avoids per-second live announcements, and reduced-motion preferences disable animation.

## Reproduce the checks

Install the pinned browser once. The subsequent tests use local synthetic data. Leave ports 8123, 5174 and 4173 free. The browser runner refuses to reuse existing servers and shuts its own processes down.

```bat
frontend\node_modules\.bin\playwright.cmd install chromium --only-shell
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run build
npm --prefix frontend test
npm --prefix frontend run test:browser
.venv\Scripts\python.exe -m compileall -q api backend cli engine benchmarks scripts tests frontend\tests
.venv\Scripts\python.exe -m pytest -q
git diff --check
```

`npm test` in `frontend` uses the Playwright runner for Node-only component and contract tests. The browser suite builds the production bundle, starts the synthetic API plus Vite development and preview servers, and checks rendering, keyboard interaction, reflow with 200% text, reduced motion, accessibility with axe, failure recovery and actual API integration. The API suite compares its schema with the checked-in OpenAPI document. To check other engines:

```bat
frontend\node_modules\.bin\playwright.cmd install firefox webkit
npm --prefix frontend run test:browser -- --browser=firefox
npm --prefix frontend run test:browser -- --browser=webkit
```

Screenshots are regenerated in the ignored `frontend\screenshots\` directory, with separate Firefox and WebKit subdirectories. The six linked PNGs above are selected Chromium captures for review. Check them visually before replacing them. Automated checks cannot establish screen-reader usability or live GitHub behavior.

Dependency audits contact the npm registry separately from the test suite:

```bat
npm --prefix frontend audit --audit-level=low
npm --prefix frontend audit signatures
```

## File map

This guide and the six PNGs linked above accompany the following files. The README is the only change to a pre-existing file.

| Area | Files |
| --- | --- |
| Entry point and setup | [README](../README.md), [index.html](../frontend/index.html), [main.tsx](../frontend/src/main.tsx), [package.json](../frontend/package.json), [lockfile](../frontend/package-lock.json), [tsconfig.json](../frontend/tsconfig.json), [Vite](../frontend/vite.config.ts), [ignored outputs](../frontend/.gitignore) |
| Interaction and presentation | [App.tsx](../frontend/src/App.tsx), [Report.tsx](../frontend/src/Report.tsx), [Icon.tsx](../frontend/src/Icon.tsx), [styles](../frontend/src/style.css), [illustration](../frontend/src/investigate.svg), [brand mark](../frontend/public/lens.svg) |
| HTTP and validation | [client.ts](../frontend/src/client.ts), [contract.ts](../frontend/src/contract.ts) |
| Offline tools | [Playwright configuration](../frontend/playwright.config.ts), [synthetic API](../frontend/tests/offline_api.py), [response fixtures](../frontend/tests/fixtures.ts), [browser harness](../frontend/tests/browser/harness.ts) |
| Tests | [Components](../frontend/tests/unit/components.spec.tsx), [contract](../frontend/tests/unit/contract.spec.ts), [integration](../frontend/tests/browser/integration.spec.ts), [layout](../frontend/tests/browser/layout.spec.ts), [states](../frontend/tests/browser/states.spec.ts) |

## Integration after the API and evaluation merges

The dashboard started from the reviewed [PR #5](https://github.com/manikanth678/ContribLens/pull/5) head `beaa525189afcf83296ab11de74f437daff4511e`. Both that commit and the [PR #6](https://github.com/manikanth678/ContribLens/pull/6) evaluation changes are now in `main` at `5839504bbe3108972712d8a9f85996b88fe04bfa`. The API, OpenAPI document, classifier and CLI are unchanged between these two bases.

1. After human review, preserve the approved dashboard changes, including the new files. Fetch `origin/main` and apply only the dashboard changes on top of the combined base. Keep the API and independent evaluation instructions in the README. Both PR histories are already present.
2. The API contributor should compare the merged models, exported OpenAPI and sanitized responses with the client's validation rules. Coordinate any additional public fields through the API contract first.
3. The evaluation contributor should confirm the classifier, fixtures, datasets and historical reports are intact. Rerun the merged Python suite and the controlled fixtures in a fresh output directory. Keep the blind study separate.
4. Repeat the frontend checks and synthetic browser exercise. Review the final diff against updated `main` before publishing anything.
