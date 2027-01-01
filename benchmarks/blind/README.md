# Phase 2B · Custodian instructions

**State: design and tooling ready.** No v2 issues have been enrolled, no live collection has been authorized, and no blind result exists. [The audit](AUDIT.md) describes the exposed v1 benchmark. Keep it away from reviewers.

Use Python 3.12 with the project's pinned requirements. Run `python -m benchmarks.blind --help` from the approved checkout. Use the same code, plan, templates, rubric and Python patch version throughout the study. The workflow binds a normalized source inventory to the roster and packet and checks the frozen engine and v1 exclusions. A change after registration requires a protocol review.

## Roles and custody

| Role | Access and responsibility |
|---|---|
| Independent custodian | Verify identities, prior exposure, public eligibility and independence. Register the sample, secure the captures, issue identical packets, collect signed sheets, freeze labels and unblind once. |
| Reviewers A and B | Each receives the packet, its trusted digest and a distinct pseudonym. Work separately on all cases. No catalog, proxy strata, predictions, model explanations, live pages or AI labels. Discuss only after both sheets are locked. |
| Prediction worker | Receive only the packet, a copy of `commitment.json` and its independently recorded digest. Run the frozen engine offline without access to reviews or labels. Return frozen predictions and their digest privately. |
| Developers | Review the preregistered protocol and synthetic tests. No access to the study workspace, results or per-case decisions during development. Never use the holdout to tune, retry errors selectively or choose a model. |

Use separate access-controlled storage outside **every** Git checkout, including ignored folders. Keep the raw sampling log, permission records, pseudonym key, reviewer sign-offs, original CSVs and labels with the custodian. The CLI rejects study paths in worktrees and creates new artifacts exclusively. Filesystem checks cannot enforce who can read an external directory.

Before each handoff record the exact lowercase SHA-256 in a separately controlled, timestamped log. Verify the recipient's bytes against the logged hash. On PowerShell, use `(Get-FileHash -Algorithm SHA256 $path).Hash.ToLowerInvariant()`. Never replace a trusted hash with one calculated from a suspect file. Hashes detect changes; verifying human identity, independence, actual chronology and public origin requires an accountable custodian. Abort on leakage or changed files.

## 1 · Register before collection

[Plan](plan.json) · [Sampling frame header](frame.csv) · [Review sheet header](review_template.csv)

Select **100 real public GitHub issues**, at most four per repository and at least 25 repositories. Start from a documented, independently assembled public issue frame. Before selection, record the sampling window, repository list, public issue checks, inclusion rules, search/sampling method, exclusions and supporting metadata in the private log. Exclude PRs as roots, known missing roots, made-up IDs, fixtures, private/internal sources and all 40 v1 repositories across both splits. Check repository renames, transfers, forks, mirrors and equivalent projects manually. The loader checks case-insensitive slugs and canonical issue URLs; it cannot discover aliases offline.

Copy `frame.csv` outside Git. Provide a canonical `https://github.com/OWNER/REPO/issues/NUMBER`, exactly one `stratum` and the actual UTC `public_issue_verified_at` (`YYYY-MM-DDTHH:MM:SS[.ffffff]Z`) for each eligible candidate. This is prior verification of a real public issue. Evidence for annotation will have its own capture time. Supply no proposed classes, notes, predictions or private identifiers. If gathering the frame requires live calls, obtain authorization first.

Use the first applicable stratum below, based on public metadata before the study capture. Record the earlier evidence of a real gap for the first three strata. A reference to a limited or inaccessible source does not authorize access to that source.

| Stratum | Count | Observable basis |
|---|---:|---|
| `secondary_lookup_gap` | 2 | Previously unresolved secondary number or PR reference, including a secondary 404 |
| `listing_gap` | 2 | Previously incomplete comments or timeline, e.g. page truncation or rate limiting |
| `pr_or_review_gap` | 1 | Previously unavailable linked PR details, verified link query or submitted reviews |
| `reference_heavy` | 15 | Multiple public references, cross-repository links or discussion/issue ambiguity |
| `inactive_open` | 20 | Open, unassigned, latest issue/comment activity older than 90 days |
| `assigned_or_closed` | 20 | Current assignment or closure |
| `active_discussion` | 20 | Remaining recent open issues with at least two comments |
| `quiet_open` | 20 | Remaining recent open issues with zero or one comment |

These strata seek a range of decisions and operational failures. Class counts are unknown until review. A prior gap may recover. Keep the actual capture and report the observed failure mix, including gaps in coverage. Never create failures, substitute cases or revise a judgment to meet a target. The 13 synthetic fixtures and v1 missing-root control have separate runs.

For more than 100 candidates, `register` allocates in plan order, taking each stratum in ascending `c_` + first 16 hex digits of SHA-256 of the lowercase URL. It respects the repository cap, rejects duplicates and stops if a quota cannot be filled. This deterministic, purposive sample does not estimate GitHub-wide prevalence. Archive the complete frame including unused rows. The registered order is sorted by opaque ID. No case replacements after registration.

In the commands below, variables stand for custodian-supplied external paths and previously recorded hashes. `$study` and `$packet` must be new directories with existing parents. `$private` is an existing, restricted directory separate from both. Do not run the sequence as a batch.

```powershell
python -m benchmarks.blind register $frame $study
```

Record `roster_sha256` as `$rosterHash`. The private `roster.json` includes version, frame hash, registration time, protocol hash, selected issues and strata. Review it and retain the original read-only.

## 2 · Collect only after explicit approval

**This step is live.** No full run, loop, automatic resume or additional batch without authorization. Use a short-lived read-only credential scoped to public data through the collector's `GITHUB_TOKEN` environment variable. Never put credentials in commands, forms, reports or archives. The example requests one issue. The limit is 1–5 **issues**; a case can require several requests.

```powershell
python -m benchmarks.blind capture $study --roster-sha256 $rosterHash --limit 1 --approved-read-only
```

The existing retriever enforces public visibility, bounded pagination, candidate and time limits, anonymous public timeline reads and authenticated read-only queries. The batch pauses between issues and stops early on quota/authentication, visibility or unexpected retrieval failures. Inspect each receipt before any separately authorized continuation. Quarantine restricted records. Retain every attempt, including failures; subsequent batches only visit uncaptured IDs. No classification occurs. For v2, a masked complete record becomes partial because redaction could hide a claim. The historical workflow retains its original behavior.

Log each receipt's `case_id`, status and SHA-256 separately. Compare **all** captured file bytes against those receipts before freezing. Inspect for secrets, private references and sensitive free text in a restricted environment. Automatic redaction is best effort. Stop and quarantine a suspect study; do not edit frozen evidence. Remove credentials and use an offline environment for all remaining commands.

```powershell
python -m benchmarks.blind prepare $study $packet --roster-sha256 $rosterHash
```

Preparation requires every registered capture, verifies its roster and snapshot hashes, and checks status, timestamps, identity, filtering and rich completeness. `manifest.json` binds version, source digest, protocol digest, freeze time and every case's URL, capture time, retrieval status and exact snapshot digest. Record `packet_sha256` as `$packetHash`. Distribute only the unchanged packet (`manifest.json`, `snapshots/`, `review.csv`, `RUBRIC.md`) and trusted digest.

**Optional historical audit, fully offline.** To prepare an independent re-review of the 99 existing v1 issues from the original [31 December archive](https://github.com/manikanth678/ContribLens/actions/runs/52898280849), use a different destination. `$source` contains the original report and `snapshots/`. The importer verifies the pinned report and 100 real snapshot hashes, withholds the known missing-root control and strips class-coded identifiers, original ordering, candidate metadata and predictions from the handoff. It preserves the public snapshot bytes. This packet supports review and reconciliation only; its version is rejected by blind prediction and scoring.

```powershell
python -m benchmarks.blind historical $source $auditPacket
```

## 3 · Review, reconcile and seal

Give each person only the read-only packet and [review instructions](RUBRIC.md). Verify its manifest and each snapshot before review. Each reviewer copies `review.csv` outside the packet, completes it alone and privately signs off on their file's digest. Preserve both byte streams as `$private/a.csv` and `$private/b.csv`. Validate separately; use the reviewers' independently supplied hashes as `$aHash` and `$bHash`.

```powershell
python -m benchmarks.blind validate $packet $sheet --packet-sha256 $packetHash
python -m benchmarks.blind reconcile $packet $private --packet-sha256 $packetHash --a-sha256 $aHash --b-sha256 $bHash
```

`reconcile` locks the originals in `review_lock.json` and prepares `consensus.csv`. Record `lock_sha256` as `$lockHash`. Require a joint reason and frozen citations for **every disagreement or uncertainty flag**. Unflagged agreements cannot be overwritten. For a jointly confirmed evidence gap, record Gray and the reason. If consensus is outstanding, stop. Both people must approve the digest `$consensusHash` of the finished file, even if it contains only the header. Confirm the identities, attestations and absence of prediction exposure before using the following flag.

```powershell
python -m benchmarks.blind seal $packet $private --packet-sha256 $packetHash --lock-sha256 $lockHash --consensus-sha256 $consensusHash --human-reviews-confirmed
```

For v2, all four classes must occur among complete cases. If coverage is missing, preserve the study, document the shortfall and stop before prediction. `labels.json` stays private and binds the original pair, consensus, packet, judgments, review statistics and seal time. Record `commitment_sha256` as `$commitHash`. Send only the packet, a copy of `commitment.json` and its digest to the prediction worker. The commitment contains a whole-file label hash, version, packet hash and seal time.

## 4 · Predict once, verify and unblind once

The prediction worker uses a fresh `$predictions` path outside the packet. Prediction loads no private reviewer files. `classification_clock` is the individual capture time; `started_at` and `finished_at` record actual execution after sealing. Archive the predictions and record `predictions_sha256` as `$predictionHash` before any label join. `replay` verifies exact reproducibility using the same Python patch version and source inventory. Both operations stay offline.

```powershell
python -m benchmarks.blind predict $packet $commitment $predictions --commitment-sha256 $commitHash
python -m benchmarks.blind replay $packet $commitment $predictions --commitment-sha256 $commitHash --predictions-sha256 $predictionHash
```

The custodian alone runs the next command with the archived predictions. `score` verifies replay, reconstructs the sealed decisions from the two originals and joint file, checks every commitment, then creates `$private/result.json` exclusively. Retain the logged digests and execution times. Do not rerun for model selection. Keep review records private even after finalization.

```powershell
python -m benchmarks.blind score $packet $private $predictions --commitment-sha256 $commitHash --predictions-sha256 $predictionHash
```

**Exit codes:** 0 means the requested stage succeeded. A successful packet preparation or replay can include failed retrievals. Exit 1 flags an incomplete capture batch, missing classifier output at prediction, or an incomplete evaluation/false Green requiring review at scoring. Exit 2 rejects invalid inputs or unsafe destinations; 130 indicates interruption. No automatic publication. A complete collection can still require safety review.

### Reading the result

- `metrics.total` retains all 100 scheduled cases. `coverage` is eligible complete cases / scheduled. The `complete_retrieval` and `adjudicated` subsets coincide for v2. All cases have reviewed labels. Failed or partial evidence remains Gray and earns zero credit, including a matching Gray. A classifier crash leaves the prediction missing and retains a valid retrieval in the complete denominator.
- Confusion matrices use expected rows and predicted columns. Precision = credited hits / predictions of that class; recall = credited hits / expected support; F1 = twice credited hits / (support + predictions). Macro-F1 averages the four unrounded F1 values only with support for all classes. Undefined ratios are `null`. `false_available_rate` is false Greens / all reference non-Greens. Report counts, Green precision, abstentions and missing predictions alongside it.
- `annotation` records pre-reconciliation agreement, disagreements, uncertain cases and joint decisions. Flags can overlap. Failure categories count affected cases per category; a case may have multiple categories. A reference-stage 404 cannot identify the exact endpoint by itself.
- Case-level Wilson 95% intervals accompany credited agreement, false Green rate, Green precision and coverage. `repository_bootstrap` gives descriptive 2.5th–97.5th percentile intervals from 2,000 resamples of whole repositories with replacement (seed `20261231`). It reports the number of draws with defined denominators. A bootstrap can collapse at zero observed events; include the Wilson bounds. Neither method removes selection bias, correlated evidence, incomplete public coverage or human uncertainty.
