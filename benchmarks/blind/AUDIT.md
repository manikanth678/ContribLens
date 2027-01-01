# Phase 2B · Independent benchmark audit

**1 January 2027 UTC. Historical evidence only.** The v1 catalog has zero independently human-adjudicated issue labels. Its holdout has already been exposed. The figures below describe agreement with candidates at specific historical capture times. There is no blind score or new live result. Do not give this document to reviewers.

## Scope and inventory

The baseline was the fetched `main` at `f99da7241454e8ff02b8a35985ef3e985e0265e6`. Its tree matched merge `928bd55855a0955c9c730649a1ef58d3ddde6997`. The independent `feat/blind-evaluation` worktree uses that engine, collector, dependencies and frozen inputs. All 23 measured source files in the 31 December report matched the baseline after LF normalization. Among those 23 files, only `benchmarks/evaluate.py` and `benchmarks/reporting.py` changed in Phase 2B.

| Changes for review | Purpose |
|---|---|
| [Evaluator](../evaluate.py), [reporting](../reporting.py) | Label and evidence provenance, credited precision/F1, macro-F1 and descriptive uncertainty. Preserve existing denominators, classifier calls and failure exits. |
| [CLI](__main__.py), [protocol](protocol.py), [preparation](prepare.py), [packet](packet.py) | Register and validate the versioned sample, limit authorized captures, hash and verify inputs, and prepare prediction-free evidence. |
| [Annotations](annotations.py), [blind evaluation](evaluation.py) | Check independent records and joint decisions, seal external labels, verify offline predictions, report aggregate results and repository-level uncertainty. |
| [Blind tests](../../tests/test_blind_evaluation.py), [reporting tests](../../tests/test_evaluation_reporting.py) | Mocked workflow, access boundaries, chronology, leakage, tampering, abstention, controls, metric and compatibility regressions. |
| [Instructions](README.md), [plan](plan.json), [frame](frame.csv), [rubric](RUBRIC.md), [review columns](review_template.csv) | Preregister selection, explain the human decision process, and separate reviewer, custodian and prediction roles. |

The [v1 manifest](../benchmark_manifest.json), [catalog](../label_catalog.json), [full input](../real_dataset.json), [development](../real_dataset_dev.json) and [exposed holdout](../real_dataset_holdout.json) were checked for canonical identity, duplicate cases, label/metadata agreement, class counts, exact split membership and case-insensitive repository overlap.

| Cohort | Cases | Repositories | Green | Yellow | Red | Gray |
|---|---:|---:|---:|---:|---:|---:|
| v1 candidates, including one missing-root control | 100 | 40 | 25 | 25 | 25 | 25 |
| Development | 75 | 31 | 19 | 18 | 19 | 19 |
| Exposed holdout | 25 | 9 | 6 | 7 | 6 | 6 |
| [Independent synthetic fixtures](../cases/) | 13 | Separate | 2 | 3 | 5 | 3 |

- The development and holdout repository sets have an empty intersection. The two largest repositories account for 14 and 12 cases. Repository dependence and exposure limit generalization.
- There are 99 existing issues and one deliberate live missing-root control, `GRY25`. All 100 `observed_at` values give only the date `2026-12-29`. The manifest describes AI-assisted candidate review. A date, a prior check or a prediction match cannot establish human adjudication.
- The catalog lists 146 citations (126 distinct URLs). Every case cites its root, 57 cite only that root, and 24 Gray entries also cite mutable GitHub search queries. All 25 recorded opening dates agree with the December 31 issue snapshots. One of the 24 recorded Gray update timestamps differs (`GRY21`). Sixteen issues have an `updated_at` date after December 29, including seven Green candidates. Updates can affect availability; this comparison alone cannot attribute a disagreement to drift or classifier error.
- All 13 fixtures ran at `2026-12-20T00:00:00Z`. Eleven are eligible ordinary cases. The invalid-schema and failed-retrieval controls test abstention. The 24 additional controlled failure scenarios mentioned in v1 metadata are specifications, outside the 13 executed fixtures.

## Frozen replay findings

| Original public run | Captures (UTC) | Hosted candidate agreement | Offline replay on baseline and Phase 2B | Operational failure |
|---|---|---:|---:|---|
| [52712395925](https://github.com/manikanth678/ContribLens/actions/runs/52712395925), `6788b914aabbe7b70c6f80ebc152dab523313236` | Dec 30, 08:31:41–08:39:44 | 81/100 | 86/100 | GRN21, exit 1 |
| [52898280849](https://github.com/manikanth678/ContribLens/actions/runs/52898280849), `4e7502ff66276a87c03004960a7c6a8823c58a4b` | Dec 31, 04:03:17–04:11:10 | 83/100 | 83/100 | YLW22, exit 1 |

The earlier run used an older engine and reporting logic. Its original three false Greens and 81 credits remain part of that record. The 86 credits use the merged engine on those same earlier captures. In both baseline and Phase 2B replay, `RED10` received one additional redaction in the new output copy. All 113 original input hashes and clocks were verified in each archive. December 31 replay reproduced all 113 snapshot bytes exactly.

**December 31 breakdown:** 100 attempted, 98 complete, one partial and one failed control. The 83 credits consist of 82 complete matches plus `GRY25`. The complete-case denominator was 98; development was 62/75 and exposed holdout 21/25. The complete-case macro-F1 was 0.8362. Separate split replays matched the corresponding full-replay rows. Neither cohort had any eligible human reviews.

| Candidate ↓ / prediction → | Green | Yellow | Red | Gray | Credited precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Green | 17 | 3 | 5 | 0 | 1.0000 | 0.6800 | 0.8095 |
| Yellow | 0 | 19 | 3 | 3 | 0.8261 | 0.7600 | 0.7917 |
| Red | 0 | 0 | 25 | 0 | 0.7143 | 1.0000 | 0.8333 |
| Gray | 0 | 1 | 2 | 22 | 0.8800 | 0.8800 | 0.8800 |

The end-to-end **candidate** macro-F1 was 0.8286. False Greens were 0/75 non-Green candidates (descriptive 95% Wilson interval 0–4.87%); Green precision was 17/17 (81.57–100%). Retrieval coverage was 98/100 (93.00–99.45%). The agreement interval for 83/100 was 74.45–89.11%. These case-level intervals ignore repository dependence, sampling bias, label uncertainty and temporal drift. Zero observed false Greens cannot establish zero risk.

### Failure and safety checks

The [evidence schema](../../docs/evidence_schema.md) requires the rich collector's public identity, timestamps, comments and edits, discovery scope, PR provenance, reviews and error accounting. Complete discovery requires `verified_links`, `timeline_cross_references`, `issue_body` and `comments`. A later failure resolving an individual candidate still makes the capture partial. Compact exports cannot establish full discovery. The guarded classifier abstains on incomplete evidence. Replay uses the original observation clock; a rerun cannot refresh an old issue.

At `2026-12-31T04:06:55.878913Z`, [YLW22](https://github.com/chunxiaoxx/nautilus-compass/issues/72) retained a claim, all four discovery sources and an unresolved secondary reference to `#71`. The [earlier investigation](../PR4_REVIEW.md) traced the 404 to the issue lookup; the collector never requested `/pulls/71`. The normalized error stage alone cannot establish the endpoint or the missing record's type. The candidate remains Yellow. The result remains **partial / Gray**, zero credit, in the scheduled denominator and outside complete retrieval. The full and development replays still exit **1** with:

```text
real has 1 failed or unfinished cases; first: YLW22 (operational_failure) pull_request HTTPStatusError 404
```

Only `GRY25` satisfied the explicit missing-root control. The earlier `GRN21` failure remains in its original artifact; the later archive contains positive discussion verification. No new probe was made. The [new protocol](README.md) gives no operational failure control credit, including a Gray match. It retains failed rows and reports missing classifier output separately.

## Review handoff and freeze

The local historical packet contains **99 blank review rows** and the 99 existing issue snapshots (98 complete, one partial). The missing-root control and all synthetic fixtures were withheld. The 526 available citation targets comprise 99 roots, 144 comments, 94 PRs, 188 submitted reviews and one verified discussion. Class-coded IDs, ordering, candidate notes, predictions and diagnostics from the source report were excluded. All decision cells were verified blank. Pattern checks found no credential matches. Public text still warrants a human privacy check before restricted distribution.

The historical importer can recreate a new packet from the pinned archive; a new freeze time produces a new manifest digest. A historical re-review can identify candidate issues for a separately versioned record. It cannot restore blindness to the exposed cohort. For the new study, [the design](plan.json) reserves 100 public issues across at least 25 other repositories. The actual sampling frame, roster, evidence, two human submissions, reconciliation, sealed labels and predictions remain outstanding.

### Integrity record

SHA-256 of tracked text uses CRLF → LF normalization. The v1 asset, fixture, engine, protocol and snapshot inventories hash `json.dumps(mapping, sort_keys=True).encode()` with hashes keyed by asset stem, fixture filename, project-relative source path or case ID respectively. The protocol includes the engine, backend, benchmark Python sources, requirements, plan, CSV templates and rubric. Snapshot files, original reports, generated manifests and external records use exact bytes.

| Item | SHA-256 |
|---|---|
| v1 full dataset, LF | `3df9332c8480b77d3ec8c28fa9bbe207f50c39838f65ab332e461ebaea046571` |
| Five v1 assets, LF inventory | `e18562eefba43940a4f79fd7dc8a71001921003cbcad705d48c9e1c8097a09b5` |
| 13 fixtures, LF inventory | `372d3f4500144ed4ffc1a329bc7e7d9b1e03e5679ee478960659306f8a282066` |
| Six engine files, LF inventory | `ce12dc943708395ef765c140ed1ee243caffec01e58cb2cb324d31d85f2044d3` |
| Dec 30 report | `17c7cf01fc1cceab468f944e55c938b0da5a0f9131807225ff60447a195605b2` |
| Dec 30 snapshot inventory (113) | `9932f78206051b028ab102226226bf1cf93aaa5561ea2b5f28ed58aebccd0231` |
| Dec 31 report | `5d6eb5af88a244c027f52691eaab5ae89c52bbf2d1de97816ca74b80b0455ecf` |
| Dec 31 snapshot inventory (113) | `71d10fab51dc9cc78924ba6bf0ced446890faa17c9af4458c7093c7428c80e64` |
| Dec 31 YLW22 snapshot | `f60a1aeadee6523704355915c9fcd43f73332732e79372c4742366f78fd9646e` |
| Local historical evaluation inventory before and after (2,020 files, 20,604,645 bytes) | `78bd581ac185579de127657394d3e320c6a76bdb77856c6393a3af4937ffa8a7` |
| Phase 2B design, LF | `50862e179e6a71fca72f9b8edd0b8b4aa8257802c1c91e8f80c65c9aa60a396a` |
| Phase 2B protocol, LF inventory | `c88475acca64599ab3989a6b1d104249c225afad751b5b69ada855a779142b03` |
| Local v1 review manifest, `2027-01-01T02:16:31.984646Z` | `1a51fcffbe360cba993f1f7f390d2209bd0ab5216068758e5000bfb9e96639ec` |
| Local blank v1 review CSV | `c63ee566b1bc56566ee1cdc5a860bf1c505ed145ca4cdd5438de8dc588e1155c` |
| Local v1 reviewer ZIP, 102 files | `42c7e3b93484bfb4e00363bbc208d0bee3a41b9c82332e22e1bdd3dd92b5871e` |

## Offline verification

Verification used Python 3.12.10 with pinned dependencies and network calls blocked in the suite and child interpreters. The initial guard stripped the CLI tests' dummy credential; allowing only the literal mock value in that child environment restored the expected baseline without any repository changes. The clean baseline passed **667 tests**; Phase 2B passed **758**. Dependency checks, compilation and all 13 fixtures passed. Ruff passed for the new Python files and the syntax/Pyflakes checks across all changed Python files.

Two disposable, fully mocked CLI exercises of 100 artificial cases each covered complete retrieval and simulated gaps, including immutable prediction replay. Separate reference formulas agreed with reporting on 1,000 generated cohorts (103,043 rows) and the historical replays. The synthetic exercises produced no study observations or human reviews.

Use fresh output directories. `$dec30` and `$dec31` refer to the trusted original `classifier-evaluation` directories. Preserve `--replay`; `--resume` may contact GitHub. Expect exit 1 for both full replays and December 31 development, and exit 0 for the fixture-only and exposed-holdout checks.

```powershell
python -m pip check
python -m compileall -q backend cli engine benchmarks tests
python -m pytest -q -p no:cacheprovider
python -m benchmarks.evaluate --fixtures --output-dir evaluation-output/check-fixtures
python -m benchmarks.evaluate --fixtures --real --replay $dec30 --output-dir evaluation-output/check-dec30
python -m benchmarks.evaluate --fixtures --real --replay $dec31 --output-dir evaluation-output/check-dec31
python -m benchmarks.evaluate --real --dataset benchmarks/real_dataset_dev.json --replay $dec31 --output-dir evaluation-output/check-dev
python -m benchmarks.evaluate --real --dataset benchmarks/real_dataset_holdout.json --replay $dec31 --output-dir evaluation-output/check-exposed
```

Compare all existing metric fields, row fields except execution-time `classified_at`, input and sanitized hashes and classification clocks between baseline and modified replay. They matched. New reporting fields are additive. Reports include execution metadata and therefore have distinct file digests.
