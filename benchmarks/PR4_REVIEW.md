# PR #4: evaluation failure and classifier review

**31 December 2026 (UTC) · Conditional merge recommendation.** YLW22 showed no generic collector defect. [PR #4](https://github.com/manikanth678/ContribLens/pull/4) is safe to merge on this finding if reviewers accept that an unresolved secondary reference forces Gray and project policy permits an incomplete manual evaluation. If a successful manual run is required, hold the merge.

## 31 December: hosted evaluation at `4e7502f`

At [commit `4e7502f`](https://github.com/manikanth678/ContribLens/commit/4e7502ff66276a87c03004960a7c6a8823c58a4b), GitHub reported the PR open and mergeable, zero commits behind `main`, with no unresolved threads. The [pytest check](https://github.com/manikanth678/ContribLens/actions/runs/52897737880/job/163764846797) passed; no PR checks were pending or failing. The separate [manual evaluation 52898280849](https://github.com/manikanth678/ContribLens/actions/runs/52898280849) attempted all 100 real cases and exited **1**. YLW22 was the sole unexpected operational failure.

### YLW22: tracing the secondary 404

The hosted snapshot at `04:06:55.878913Z` contains [chunxiaoxx/nautilus-compass#72](https://github.com/chunxiaoxx/nautilus-compass/issues/72), its [one comment](https://github.com/chunxiaoxx/nautilus-compass/issues/72#issuecomment-8128321965), all four discovery sources, zero PRs and `pull_request / HTTPStatusError / 404`. Its only shorthand reference occurs in the issue body: “a Japanese version is proposed in [#71](https://github.com/chunxiaoxx/nautilus-compass/issues/71)”. The [snapshot sanitizer](snapshots.py) strips the discovery suffix, so the saved error alone cannot identify the endpoint.

Read-only checks at 04:21–04:22 UTC established the following:

1. The public repository, root issue, comments and [timeline](https://api.github.com/repos/chunxiaoxx/nautilus-compass/issues/72/timeline) were available. GitHub returned zero closing PR links. The timeline's sole cross-reference pointed to a different issue. GitHub rendered `#71` as an issue link.
2. The [collector](../backend/pull_requests.py) received **404** from [`GET /repos/chunxiaoxx/nautilus-compass/issues/71`](https://api.github.com/repos/chunxiaoxx/nautilus-compass/issues/71) while resolving the shorthand. The discussion lookup returned `NOT_FOUND`. The raw error was `pull_request:issue_body / HTTPStatusError / 404`. The collector made **zero** requests to `/pulls/71`. Normalized evidence matched the hosted snapshot except for `fetched_at`.
3. Independent anonymous and authenticated probes returned 404 on both the issue route and the [PR route](https://api.github.com/repos/chunxiaoxx/nautilus-compass/pulls/71). Authenticated GraphQL returned `NOT_FOUND` for `issueOrPullRequest`, `issue`, `pullRequest` and `discussion` number 71 while resolving #72 in the public repository. The public #71 page returned 404 without a redirect or deletion notice. These responses establish that #71 was inaccessible at the time. Its type and whether it was deleted or hidden remain unknown.

The [30 December capture](https://github.com/manikanth678/ContribLens/actions/runs/52712395925) at `08:35:26.272412Z` had identical root issue and comment data, zero PRs and a complete Yellow result. It did not retain the secondary response. In isolated offline tests with identical mocked inputs, both `6788b91` and `4e7502f` returned complete/Yellow for an accessible ordinary issue and partial/Gray for an unresolved 404.

The newer collector also checked for a public discussion. In the 31 December hosted capture this resolved the earlier GRN21 failure: GitHub verified [Neovim Discussion #43502](https://github.com/neovim/neovim/discussions/43502) and retrieval completed. YLW22 lacks equivalent positive evidence.

### Offline replay and scoring

The [guard](../engine/classifier.py) retained the ownership claim for inspection and returned **Gray** because retrieval was **partial**. The frozen label remains Yellow. The [evaluator](evaluate.py) kept YLW22 in the scheduled denominator, excluded it from complete retrievals and gave it zero credit. GRY25 alone qualified for the expected missing-root 404 control. Only saved evidence contributed to replay scores.

| Measure | Hosted run and offline replay |
|---|---:|
| Controlled fixtures | 13/13 |
| Complete real retrievals | 98/100 |
| Credited candidate agreement | 83/100 (82 complete matches + GRY25) |
| Complete candidate agreement | 82/98 |
| Development / exposed holdout | 62/75 and 21/25 |
| Green predictions | 17 |
| False Greens among non-Green candidate labels | 0/75 |

All 100 labels, the repository-disjoint 75/25 split and all 13 fixtures remained frozen. No independent human adjudication was available. These figures describe candidate agreement on this capture; the 86/100 comparison below uses the earlier snapshots.

With the downloaded artifact in the ignored source directory, use a fresh output directory for each replay:

```powershell
python -m benchmarks.evaluate --fixtures --real --replay evaluation-output/ci-final/classifier-evaluation --output-dir evaluation-output/pr4-52898280849-replay
```

All 23 measured source hashes matched the hosted revision after line-ending normalization. With network, retrieval and quota calls blocked, all 113 snapshot hashes, capture and classification clocks, predictions, diagnostics and metrics matched. Replay preserved `incomplete` and exit **1**: `real has 1 failed or unfinished cases; first: YLW22 (operational_failure) pull_request HTTPStatusError 404`. All **667 tests passed** offline on Python 3.12.10, including [unresolved references](../tests/test_reference_resolution.py) and [control credit and replay](../tests/test_evaluation_reporting.py).

| File | SHA-256 |
|---|---|
| Hosted `evaluation_report.json` | `5d6eb5af88a244c027f52691eaab5ae89c52bbf2d1de97816ca74b80b0455ecf` |
| Hosted `snapshots/YLW22.json` | `f60a1aeadee6523704355915c9fcd43f73332732e79372c4742366f78fd9646e` |
| Local replay `evaluation_report.json` | `771be411316f29718f0cf2f92992403dbe3ffb270a214d9a730a9829dfd391c0` |

## 30 December: original audit and integration

### Repository and CI

- At the start of the review, `HEAD` and the fetched `origin/feat/classifier-evaluation` both resolved to `6788b914aabbe7b70c6f80ebc152dab523313236`. `origin/main` resolved to `1e8ee8f6b7ea01544ccade6d98537bc1d740ed36`; the merge base was `d21b6a60170c6b08dc762b89fdfba2756a66991b`. The PR was 19 commits ahead and three behind. GitHub reported zero unresolved threads, one passing [pytest check](https://github.com/manikanth678/ContribLens/actions/runs/52712121890/job/163136718215) and no pending checks. That result covers the published head only.
- The [30 December manual evaluation](https://github.com/manikanth678/ContribLens/actions/runs/52712395925) ran on the same head with Python 3.12.16. Its regression step passed 378 tests. The separate evaluation step exited 1. Upload ran under `if: always()`, preserving the failed run for diagnosis.
- The pre-commit review covered 33 tracked modifications and five new files on `t3/classifier-evaluation-reliability-pr4`. The original `t3/classifier-evaluation-reliability` branch remains at `1e8ee8f`. Verification used saved data and synthetic tests only.

### Local workflow resolutions

The only changes unique to `main` upgrade `actions/setup-python` from v5 to v6. `git merge-tree` identified one conflict in each workflow because the PR also changed adjacent checkout and setup lines. Isolated three-way comparisons verified the resolutions before integration. The resolved files include every change from `main` and preserve the PR's Python 3.12 setting, disabled checkout credential persistence and read-only access.

| Workflow | Main commit | Additional retained behavior | Resolved Git blob |
|---|---|---|---|
| [evaluate.yml](../.github/workflows/evaluate.yml) | `501405a` | Manual dispatch, regression tests, 105/115-minute step/job limits, read-only discussions and an always-run upload limited to reports and snapshots | `3bef6e879766b77d2fcb619d9ac101a7e10d5a88` |
| [tests.yml](../.github/workflows/tests.yml) | `3218523` | Push and PR checks, dependency and compilation checks, pytest and offline fixtures with no live token | `a710902f45e018a755cfab60f6406a51c438a8ee` |
| [investigate.yml](../.github/workflows/investigate.yml) | `1e8ee8f` | Manual dispatch, quoted issue URL passed through the environment, read-only discussions and a ten-minute timeout | `4fc6e45ad3caf175e8d41cd3b7afeca033ed9e9b` |

Merge `14ef19a` joined `6eeb0d1` and `origin/main` at `1e8ee8f`. Applying the previously tested `reviewed-conflicts.patch` resolved all three conflicts to the blobs above. The merge tree matched the reviewed tree exactly. The subsequent smoke check in `4e7502f` extended only the manual investigation workflow.

### Manual Neovim smoke check

With separate approval, the optional smoke check can be dispatched through the [investigation workflow](../.github/workflows/investigate.yml) on the reviewed PR branch:

```powershell
gh workflow run investigate.yml --repo manikanth678/ContribLens --ref feat/classifier-evaluation -f url=https://github.com/neovim/neovim/issues/43518 -f neovim_smoke=true
```

The optional input defaults to `false`, preserving ordinary investigations. In smoke mode, the [check](../scripts/smoke_neovim.py) accepts only the exact issue URL and uses the job's read-only `github.token`. First, an independent GraphQL query must confirm public `neovim/neovim` Discussion #43502 and its canonical URL. Then the production retriever must return valid, complete evidence for #43518, all four discovery sources, no errors and the same verified discussion. Public timeline requests remain anonymous. If the issue loses its reference, inspect the changed source before interpreting the failure.

Success requires both checks regardless of current assignment, PR status or classification. This mode runs no benchmark, saves no snapshots and uploads no artifacts. Its logs omit response bodies and credentials. The [16 additional smoke tests](../tests/test_neovim_smoke.py) passed with network access blocked.

### Why the 30 December workflow failed

The saved report says `incomplete` with `real has failed or unfinished cases`. Every one of the 100 real rows was attempted between 08:31:41 and 08:39:44. The report spanned 485 seconds, with a maximum gap of 10.03 seconds between successive real captures. There was no recorded timeout, rate-limit error or unfinished case. The workflow had a 105-minute evaluation-step limit and a 115-minute job limit.

| Input | Observation | Accounting |
|---|---|---|
| [GRN21 · Neovim #43518](https://github.com/neovim/neovim/issues/43518) | The root issue was retrieved. At 08:33:15 the collector recorded `pull_request / HTTPStatusError / 404` while resolving a secondary reference. | Partial → Gray, no credit. The **only unexpected operational failure**; exit 1 is correct. |
| [GRY25 · HTTPie #999999](https://github.com/httpie/cli/issues/999999) | At 08:39:44 the requested root issue returned `issue / HTTPStatusError / 404`. | Failed root → Gray, credited only as the explicit missing-issue control. |
| `gray_invalid_schema`, `gray_retrieval_failed` | Deliberately malformed and failed controlled inputs. | Both required Gray. All 13 controlled outcomes passed, including 11 valid, complete cases. |
| Remaining real rows | 98 complete; 80 baseline matches and 18 disagreements. | Candidate-label disagreements did not cause the failed job. |

**Root cause.** The Neovim issue body used `#43502` alongside [discussion #43502](https://github.com/neovim/neovim/discussions/43502). The old collector treated ambiguous numbers as issue/PR candidates. The issue endpoint returned 404 and the collector reported a PR discovery failure. Targeted REST checks found 404 on both the issue and PR routes; authenticated GraphQL confirmed the public discussion. The old snapshot lacks this positive evidence.

The repair checks a discussion only after an authenticated 404 on the exact secondary `GET /repos/{owner}/{repo}/issues/{number}` request for ambiguous shorthand. It requires an error-free GraphQL answer with matching public repository, number and canonical discussion URL. Root lookups, known PRs, permissions errors, truncation and unresolved references still fail closed. An explicitly restricted root discards the collected content.

#### Earlier targeted observations, excluded from scoring

At 10:30:07 the repaired collector resolved the discussion, completed all four discovery sources and returned Green. [Neovim PR #43607](https://github.com/neovim/neovim/pull/43607) opened at **15:02:59**. At 15:22:14 and 15:22:58 the collector again resolved the discussion and returned **Red**. GitHub verified the open PR's link to this still-open, unassigned issue. The later check found zero comments and one PR. This change demonstrates how quickly the evidence can move. Neither live observation was substituted into scoring. The original partial capture still returns Gray.

### Identical-snapshot comparison

The baseline uses the `6788b91` engine on the saved CI inputs. An infrastructure-only replay reproduced all 113 CI predictions, reasons, evidence URLs, signal kinds, classification clocks and scoring decisions. Both engines were also run directly in memory against the original captures. The revised redactor masked one additional credential-shaped field in development case RED10. All 113 sanitized inputs were byte-identical between baseline and revised replay; each engine's full decisions agreed on original and sanitized inputs.

All 18 frozen JSON files match the fetched PR after checkout line-ending normalization: the catalog, manifest, full dataset, both split files and 13 fixtures. The 100 candidate labels and the 75/25 split are unchanged. The 31 development repositories and nine holdout repositories are disjoint. Only development cases and synthetic inputs informed rule changes. The engine was frozen before the audit's development replay finished at 16:20:11. Both subsequent aggregate runs used the same 23 measured Python source hashes. The previously inspected holdout is **exposed**.

| Cohort or measure | Baseline | Revised |
|---|---:|---:|
| Controlled expectations, separate from real issues | 13/13 | 13/13 |
| All scheduled real cases, credited agreement | 81/100 | 86/100 |
| Valid complete real captures | 80/98 (81.63%) | 85/98 (86.73%) |
| Development | 59/75 (78.67%) | 64/75 (85.33%) |
| Development, complete only | 58/73 | 63/73 |
| Exposed holdout | 22/25 | 22/25 |
| Green precision, candidate labels | 18/21 (85.71%) | 18/18 |
| False available / all non-Green labels | 3/75 (4.00%) | 0/75 |
| False available / complete non-Green labels | 3/74 | 0/74 |
| Development false available / non-Green | 3/56 | 0/56 |
| Exposed holdout false available / non-Green | 0/19 | 0/19 |
| Green recall | 18/25 (72%) | 18/25 (72%) |
| Retrieval completeness | 98/100 scheduled; 98/99 existing | Same |
| Adjudicated accuracy | Unavailable | Unavailable |

Zero candidate-label false Greens remained. There are only 18 revised Green predictions. No independent human adjudication exists for these labels. Candidate agreement cannot establish real-world precision or generalization. The [29 December report](EVALUATION.md) describes another capture and code revision; its 83/100 is historical.

#### Confusion matrices

Rows are frozen labels; columns are predictions. Each cell is **baseline → revised**. The last column counts uncredited scheduled cases in that class. The GRY25 control is in Gray/Gray. GRN21 contributes one Green/Gray error. No predictions are missing here.

| Expected ↓ / predicted → | Green | Yellow | Red | Gray | Errors |
|---|---:|---:|---:|---:|---:|
| Green | 18 → 18 | 2 → 3 | 4 → 3 | 1 → 1 | 7 → 7 |
| Yellow | 3 → 0 | 17 → 22 | 2 → 1 | 3 → 2 | 8 → 3 |
| Red | 0 → 0 | 1 → 1 | 24 → 24 | 0 → 0 | 1 → 1 |
| Gray | 0 → 0 | 0 → 1 | 3 → 2 | 22 → 22 | 3 → 3 |

Seven development predictions changed to Yellow: GRN06, YLW01, YLW03, YLW15, YLW16, YLW23 and GRY14. Five now match a provisional Yellow label. GRN06 and GRY14 moved from Red to caution for incidental open-PR references; both remain disagreements. No holdout predictions changed. The 86 credits comprise 85 complete matches and GRY25. The other 14 cases comprise 13 complete disagreements and GRN21.

#### Known false Greens

The three issues were checked against the [earlier integrated run at `6b12a8b`](https://github.com/manikanth678/ContribLens/actions/runs/52561204059), the latest CI captures and targeted public REST/GraphQL observations at 10:24–10:25 UTC on 30 December. The issue bodies and comments matched at the time of the checks. All three were open with no assignees or verified closing PRs. The revised engine changes Green to Yellow on **both** sets of saved captures.

| Development case | Original → latest capture (UTC) | Evidence supporting caution |
|---|---|---|
| [YLW03 · JabRef #18107](https://github.com/JabRef/jabref/issues/18107) | Dec 29 16:16:37 → Dec 30 08:33:52 | Current `status: needs-triage` label, a [member's design question](https://github.com/JabRef/jabref/issues/18107#issuecomment-7712817237) and an [assignment request](https://github.com/JabRef/jabref/issues/18107#issuecomment-7732342239). The bot does not establish maintainer authority. |
| [YLW15 · google/langextract #732](https://github.com/google/langextract/issues/732) | Dec 29 16:17:34 → Dec 30 08:34:47 | The reporter described a prepared fix and offered a PR in the issue body. There were no comments. |
| [YLW23 · expressjs/expressjs.com #2636](https://github.com/expressjs/expressjs.com/issues/2636) | Dec 29 16:18:17 → Dec 30 08:35:30 | The reporter conditionally offered implementation. A [follow-up offer](https://github.com/expressjs/expressjs.com/issues/2636#issuecomment-8147084558) included test work. |

A follow-up at 15:30:09 found all three still open and unassigned with zero verified closing PRs. LangExtract and Express retained the same bodies, roles, comments and labels. JabRef gained [a new request](https://github.com/JabRef/jabref/issues/18107#issuecomment-8218281336) and [a reply](https://github.com/JabRef/jabref/issues/18107#issuecomment-8218285351) at 10:43 UTC. A targeted collection at 15:30:36 retained all five original comments, found seven in total, verified all four sources and still returned Yellow. No live observations changed the replay inputs.

Additional development changes: [YLW01](https://github.com/Project-MONAI/MONAI/issues/9422) has an open PR mention plus contribution interest; scope still needs human confirmation. [YLW16](https://github.com/sphinx-doc/sphinx/issues/11694) contains a maintainer design question. The existing priority of an unresolved hold over old issue activity applies. Both now match Yellow. All seven changes follow general evidence rules with no case IDs or repository-specific logic in the engine.

### Review by file and area

The audit compared the local code with the pinned PR, exercised the boundaries with synthetic inputs and checked the results directly against the saved evidence. The evaluator uses the engine's clock validation and opt-in exception propagation.

| Area | Files | What changed |
|---|---|---|
| Public retrieval | `backend/github_client.py`, `discovery.py`, `comments.py`, `evidence.py` | Bound retries and pagination, check page continuity, distinguish primary and secondary cooldowns, catch GraphQL rate errors, recheck visibility per investigation, preserve good siblings, and check author metadata, edit times and counts. |
| References and handoff | `backend/pull_requests.py`, `retriever.py`, `contract.py` | Verify issue and candidate identities, resolve public discussions, detect duplicates, keep canonical provenance, validate scope, preserve the eight-key export and write LF JSON atomically. |
| Policy | `engine/intent.py`, `rules.py`, `classifier.py` | Inspect authored prose in comments and issue descriptions; handle offers, holds, role, edits, withdrawals and overlapping PR signals. Preserve the guard on incomplete evidence. |
| Contract and presentation | `engine/schema.py`, `__init__.py`, `explainer.py`, `cli/output.py`, `investigate.py`, `classify_file.py` | Check identities, scope, chronology and review attribution. Use the guard in both CLIs. Keep reasons bounded, URLs traceable and failure diagnostics separate from JSON. |
| Evaluation | `benchmarks/dataset.py`, `snapshots.py`, `evaluate.py`, `reporting.py` | Verify frozen split and cache identity, keep replay offline, normalize line endings for source checks, protect existing evidence, strengthen redaction, preserve failure denominators, distinguish controls, validate metrics and require human-review provenance. |
| CI | `.github/workflows/evaluate.yml`, `investigate.yml`, `tests.yml` | Python 3.12 and v6 actions; read-only discussion access for manual jobs; scoped report uploads and offline controlled checks in test CI. |
| Regression coverage | `tests/test_availability_policy.py`, `test_reference_resolution.py`, `test_evaluation_reporting.py`, `test_evidence_reliability.py`, `test_transport_reliability.py`, `test_discovery.py`, `test_contract.py` | Synthetic policy, privacy, request, failure, replay and accounting regressions. |
| Test adapters | `tests/test_retriever.py`, `test_evidence.py`, `test_prs.py`, `test_cli_reliability.py`, `test_workflow.py` | Consistent mock capture clocks, roles and canonical GraphQL URLs. Original benchmark JSON was left unchanged. |
| Documentation | `README.md`, `docs/evidence_schema.md`, `benchmarks/PR4_REVIEW.md` | Decision policy, safe operating instructions, contract and this evidence record. |

#### Findings fixed and independently checked

- **Retrieval:** A malformed GraphQL `errors` field or a 404 from another request could be mistaken for successful coverage. The collector now rejects both, checks nested REST visibility before projecting records and treats duplicate pagination relations, oversized pages and repeated timeline events as incomplete. A verified discussion cannot erase an independently linked PR.
- **Priority:** The production guard and both CLIs abstain on incomplete, inconsistent or expired captures. For usable evidence, Red outranks Yellow, which outranks staleness based on issue activity. Green requires fresh evidence with no stronger signal. The audit caught missing collector metadata, cumulative clock-skew allowances and a line-wrapped conditional `/unassign` clearing a claim. The low-level `classify_issue` retains partial signals for analysis. All 2,304 synthetic combinations across core, compact and rich inputs followed the guarded priority order.
- **Accounting:** A missing-issue control requires a consistent failed envelope, one root `issue / HTTPStatusError / 404`, no hidden records or discovery coverage, a valid capture clock and Gray. Classifier crashes stay in the eligible denominator when retrieval was valid. An independent count of 13,250 scheduled rows across 200 synthetic cohorts agreed on credits, denominators, class errors and Green metrics.
- **Replay and privacy:** The two sections use one source report. Replay rejects substituted fixture contents and a truncated parent inventory. Existing reports, temporary Markdown and snapshots are protected from accidental overwrite. If redaction would turn a non-Green result into Green, the stored snapshot becomes partial and the guard abstains.

#### Reviewed commits, in order

The five patches under the ignored `evaluation-output/pr4-audit-plan/` directory were applied to the index in sequence on top of the fetched PR head. Every commit tree matched its verified clean export. The local commits are `589861e`, `df68fdc`, `a5aa983`, `389af02` and `6eeb0d1`. Three test files span two commits, so the path counts overlap.

| Order and subject | Exact scope | Verification on clean export |
|---|---|---|
| 1. `fix(backend): verify public evidence and disambiguate discussion references` | Seven backend modules listed above. In `tests/`: `test_cli_reliability.py`, `test_contract.py`, `test_discovery.py`, `test_evidence.py`, `test_evidence_reliability.py`, `test_prs.py`, `test_reference_resolution.py`, `test_retriever.py`, `test_transport_reliability.py` and `test_workflow.py`. Defer the two engine-specific assertions described in step 2. | 17 paths; 450 passed |
| 2. `fix(classifier): guard availability and prioritize active work` | All six `engine/` modules, `cli/{classify_file,investigate,output}.py`, `tests/test_availability_policy.py`, the legacy-export integration test in `test_evidence_reliability.py`, the discussion evidence URL assertion in `test_reference_resolution.py` and only the synthetic clock/metadata setup in `test_evaluation_reporting.py`. | 13 paths; 594 passed |
| 3. `fix(evaluation): preserve offline evidence and account for every scheduled case` | `benchmarks/{dataset,evaluate,reporting,snapshots}.py` and the remaining `tests/test_evaluation_reporting.py` changes. No frozen inputs or generated artifacts. | 5 paths; 651 passed |
| 4. `ci: reconcile Python setup and guard evaluation workflows` | The three workflows above, including the v6 upgrades, manual permissions, scoped upload and offline fixture check. | 3 paths; actionlint and workflow behavior checks passed |
| 5. `docs: record evidence rules and PR 4 replay findings` | `README.md`, `docs/evidence_schema.md` and this review. | 3 paths; reconstructed the reviewed tree |

### Reproduction and checks for the 30 December captures

The original artifacts are local, ignored and potentially sensitive. Inspect them only in a trusted environment. The following first two commands were used to inspect and download the existing run. Skip the download if the local source is already present.

```powershell
gh run view 52712395925 --log-failed
gh run download 52712395925 --dir evaluation-output/ci-latest
```

Use Python 3.12 with the pinned requirements. Use fresh destinations if the directories below already exist. All three `--replay` commands should exit **1**, with GRN21 as the only operational failure. The fixture-only command should exit **0**. Leave `--replay` in place; `--resume` can retrieve new evidence.

```powershell
python -m pip check
python -m compileall -q backend engine cli benchmarks tests
python -m pytest -q
python -m benchmarks.evaluate --fixtures --output-dir evaluation-output/pr4-audit-fixtures
python -m benchmarks.evaluate --real --dataset benchmarks/real_dataset_dev.json --replay evaluation-output/ci-latest/classifier-evaluation --max-wait 3700 --output-dir evaluation-output/pr4-audit-dev
python -m benchmarks.evaluate --fixtures --real --replay evaluation-output/ci-latest/classifier-evaluation --output-dir evaluation-output/pr4-audit-replay
python -m benchmarks.evaluate --fixtures --real --replay evaluation-output/ci-latest/classifier-evaluation --output-dir evaluation-output/pr4-audit-repeat
actionlint -no-color .github/workflows/evaluate.yml .github/workflows/investigate.yml .github/workflows/tests.yml
git diff --check
git diff --cached --check
```

Local verification used Python 3.12.10: **651 tests passed**, comprising 256 retrieval/contract tests, 309 policy/schema/CLI tests and 86 evaluation tests. `pip check`, compilation, actionlint 1.7.12 and Git whitespace checks passed. Separate checks covered the five new files and the workflows' triggers, permissions, versions, credential handling, timeouts, step order and artifact paths. Saved-file CLI JSON matched the guarded engine on all 113 inputs: 109 exits of 0 and four expected exits of 2 (the two negative fixtures, GRN21 and GRY25).

All 22 source hashes from the CI report matched the fetched PR. Each fresh replay matched the 113 original hashes and clocks, the sanitized snapshot hashes, all row fields except execution-time `classified_at`, and the metrics of the preceding revised replays. The development replay and full repeat ran with network access blocked; no retrieval, quota or socket attempts occurred. Both aggregate replays exited 1 with exactly `real has 1 failed or unfinished cases; first: GRN21 (operational_failure) pull_request HTTPStatusError 404`.

Report digests include execution times. Compare rows by `case_id`, the original `snapshot_sha256` to the replay's `source_snapshot_sha256`, and the sanitized `snapshot_sha256` between replays. Manifest digests below hash the UTF-8 encoding of Python's `json.dumps(mapping, sort_keys=True)`, with SHA-256 values keyed by asset stem, fixture filename or repository-relative engine path, respectively. LF normalization applies only where indicated.

| Provenance | SHA-256 |
|---|---|
| Actions artifact `18224623147` (ZIP) | `b385a266eed04f30e0b33578fe4745a382649ae481bb70d7de7abc383e201aa8` |
| Original CI `evaluation_report.json` | `17c7cf01fc1cceab468f944e55c938b0da5a0f9131807225ff60447a195605b2` |
| Frozen 100-row input, LF-normalized | `3df9332c8480b77d3ec8c28fa9bbe207f50c39838f65ab332e461ebaea046571` |
| Five benchmark assets, LF-normalized manifest | `e18562eefba43940a4f79fd7dc8a71001921003cbcad705d48c9e1c8097a09b5` |
| 13 fixtures, LF-normalized manifest | `372d3f4500144ed4ffc1a329bc7e7d9b1e03e5679ee478960659306f8a282066` |
| Frozen engine, working-copy manifest | `076dbcb42a3377484309130d6c6b5440b90d06dfcc5761be9128fc75ed4d53f1` |
| Frozen engine, LF-normalized manifest | `ce12dc943708395ef765c140ed1ee243caffec01e58cb2cb324d31d85f2044d3` |
| Local infrastructure-only `baseline-replay/evaluation_report.json` | `55ecadb5fa8caeed826314f03bc20e786d522cb3838c9a7dce02176177cdffdb` |
| Local `pr4-audit-fixtures/evaluation_report.json` | `59235eb5b3991d7aaf3f437ae87a84644d8cdc3ca0e604d2b4acee6f7da9e11f` |
| Local `pr4-audit-dev/evaluation_report.json` | `f5fbf32b2be7c8b21fc0f68a7f2d1dff8bcfe66d06d4ca14c566792086c10ad6` |
| Local `pr4-audit-replay/evaluation_report.json` | `b657cb53ce3359f7343e392f0efa1d2a0ec0994e2d3446955f18495eb3ad0d30` |
| Local `pr4-audit-repeat/evaluation_report.json` | `849e7f5f6be800811302553f0ef18bba53ac427a21d96d1405b680f288f7ed8f` |

## Merge gates and follow-up

1. **Backend owner:** review discussion disambiguation, public visibility, cross-repository identity, pagination and quota handling. Verify that a known PR 404 and an unverified secondary 404 remain incomplete. Keep the live Neovim checks separate from replay.
2. **Classifier/evaluation owner:** review the seven development changes and the remaining disagreements against the captured evidence. Inspect the redaction and control-accounting tests. Preserve v1; record proposed label changes separately with timestamp, evidence links, rationale and independent human review.
3. **Integrator:** confirm the reviewed head, mergeability, required checks and review approvals before merging. Record whether reviewers accept the unresolved secondary reference and the failed manual evaluation. Preserve exit 1 on both historical inputs: GRN21 on 30 December, YLW22 on 31 December.
4. **Only with separate authorization:** run any further live evaluation. Check all scheduled rows and the uploaded artifacts. Require successful controls, no unexplained incomplete cases and evidence review of any Green disagreements.

**Separate evidence requirement for generalization:** have independent reviewers select new repositories disjoint from all 40 existing repositories, seal a timestamped evidence snapshot and labels before predictions, resolve disagreements without seeing model output, then score the frozen engine once. Report abstentions, retrieval completeness and Green error denominators alongside any adjudicated result.

The remaining limits include time-sensitive labels, bounded source discovery, inaccessible references, role heuristics, English-language patterns, lost edit history in older exports, and work occurring outside public GitHub. A future successful collection would supply new evidence. The saved failures remain part of the record.
