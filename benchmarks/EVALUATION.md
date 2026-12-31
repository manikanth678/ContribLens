# ClaimTrace evaluation on 29 December 2026

## Scope and provenance

PR #4 was evaluated locally on Python 3.12.10 with HEAD `a41b608` and pending merge parents `d21b6a6` and `3a81d20`. The backend and engine match Person A's commit. Neither the rules nor the original labels were tuned. The 13 synthetic fixtures passed, including both negative controls.

The supplied v1 catalog covers 40 repositories. Its 75 development and 25 holdout cases have no shared repositories. The LF-normalized SHA256 of the frozen 100-row dataset is `3df9332c8480b77d3ec8c28fa9bbe207f50c39838f65ab332e461ebaea046571`. The run resumed from saved snapshots after the anonymous timeline quota reset. Each case has its own retrieval time. This is a live observational comparison with provisional labels.

## Results

The earlier [Actions run](https://github.com/manikanth678/ContribLens/actions/runs/52536640572) at `a381585` reported 83/100 correct and 3/75 false available. The log contained only aggregates and no detailed artifact was available. Collection times, failure accounting and backend versions differ, so a causal comparison is unavailable.

- End-to-end agreement was 83/100 including the expected 404. All rows were attempted.
- Complete evidence was available for 98/100 cases, with 82/98 frozen-label agreement. No real issue had a pre-adjudicated label, so adjudicated accuracy is undefined.
- 3 of 75 non-Green labels were predicted Green. Green precision was 18/21.
- Development agreement was 60/75 and repository-disjoint holdout agreement was 23/25.

Offline replay matched all 100 snapshot hashes, predictions, reasons, classification clocks and aggregate metrics. One secondary reference in GRN21 returned HTTP 404, so the live run and replay both exited 1.

| Expected / predicted | Green | Yellow | Red | Gray | Recall |
|---|---:|---:|---:|---:|---:|
| Green | 18 | 2 | 4 | 1 | 72% |
| Yellow | 3 | 17 | 2 | 3 | 68% |
| Red | 0 | 0 | 25 | 0 | 100% |
| Gray | 0 | 0 | 2 | 23 | 92% |

A Gray prediction from an unexpected retrieval failure earns no credit, even if the expected status is Gray. The HTTP 404 control is scored only on an observed failed root lookup. Operational failures make the run incomplete and return exit code 1. See the [evaluation instructions](../README.md#reproducible-classifier-evaluation) for replay and artifact conventions.

## Independent checks

Run on 2026-12-29 UTC against the frozen 2026-12-29-v1 catalog. This review uses separate public REST reads of issues, comments and referenced PRs, plus GraphQL checks for state, assignments and closing links. Observations were compared with the snapshots. The same evaluator performed the follow-up checks. Human adjudication remains outstanding. The catalog records a date without a time, which limits conclusions about drift.

Proposed label revisions were kept in a separate, unscored candidate dataset with a provenance manifest in the local evaluation output. The checks below did not change the denominators or frozen scores.

| Case | Frozen / predicted | UTC recheck | Category | Evidence and interpretation |
|---|---|---|---|---|
| [GRN06](https://github.com/nodejs/node/issues/68640) | green / red | 14:43:44 | Classifier gap | ArkType PR #1859 explicitly fixes ArkType #1858 and references the upstream Node problem. It is not a verified competing Node PR. [source 1](https://github.com/arktypeio/arktype/pull/1859) |
| [GRN16](https://github.com/home-assistant/core/issues/200236) | green / red | 14:43:49 | Likely label drift or missed link | OctoPrint PR #200266 opened on Dec 29 and is verified open. The catalog has date-only observations, so the ordering is uncertain. [source 1](https://github.com/home-assistant/core/pull/200266) |
| [GRN17](https://github.com/pandas-dev/pandas/issues/73366) | green / red | 14:43:56 | Likely label drift or missed link | PR #73370 opened on Dec 29 at 13:45 UTC. GitHub currently verifies this open fix. The precise label time is unknown. [source 1](https://github.com/pandas-dev/pandas/pull/73370) |
| [GRN18](https://github.com/matplotlib/matplotlib/issues/32874) | green / yellow | 14:44:00 | Label conflict and state change | Both verified fixes are closed unmerged. PR #32883 closed at 14:03 UTC, after the dataset commit at 13:49 UTC. Earlier PR #32876 was already closed. [source 1](https://github.com/matplotlib/matplotlib/pull/32876) [source 2](https://github.com/matplotlib/matplotlib/pull/32883) |
| [GRN19](https://github.com/denoland/deno/issues/37425) | green / red | 14:44:03 | Likely wrong label | Verified open PR #37426 predates the catalog by five days. Its resolver change addresses the reported panic. [source 1](https://github.com/denoland/deno/pull/37426) |
| [GRN21](https://github.com/neovim/neovim/issues/43518) | green / gray | 14:44:04 | Incomplete retrieval | The root issue was public. Both REST issue and PR lookups for the body reference #43502 returned 404 at 14:45:39 UTC. The guard correctly abstained. [source 1](https://github.com/neovim/neovim/issues/43502) |
| [GRN24](https://github.com/astral-sh/ruff/issues/32351) | green / yellow | 14:44:09 | Likely drift or missed history | Verified PR #32352 opened and closed unmerged on Dec 29. A historical mention of #24572 does not prove this issue was fixed. [source 1](https://github.com/astral-sh/ruff/pull/32352) [source 2](https://github.com/astral-sh/ruff/pull/24572) |
| [YLW01](https://github.com/Project-MONAI/MONAI/issues/9422) | yellow / red | 14:44:13 | Likely wrong label | Draft PR #9444 was opened Dec 28 and implements the AttentionUnet design. It is a substantive competing proposal, although GitHub did not verify a closing link. [source 1](https://github.com/Project-MONAI/MONAI/pull/9444) |
| [YLW03](https://github.com/JabRef/jabref/issues/18107) | yellow / green | 14:44:15 | Classifier gap / triage policy | A member requested design clarification. An assignment command was followed by a bot triage hold. No current assignment or verified PR. Review whether the design request alone requires caution. [source 1](https://github.com/JabRef/jabref/issues/18107#issuecomment-7712817237) [source 2](https://github.com/JabRef/jabref/issues/18107#issuecomment-7732342239) [source 3](https://github.com/JabRef/jabref/issues/18107#issuecomment-7732348114) |
| [YLW14](https://github.com/pytest-dev/pytest/issues/15833) | yellow / red | 14:44:18 | Likely drift or missed link | GitHub verifies open pytest PR #15834 on Dec 29, superseding the body-only intent scenario. [source 1](https://github.com/pytest-dev/pytest/pull/15834) |
| [YLW15](https://github.com/google/langextract/issues/732) | yellow / green | 14:44:19 | Classifier gap / body-only intent | The reporter describes a prepared symlink change and offers to open a PR. There are no comments, assignees or verified links. The frozen detector checks claims in comments.  |
| [YLW16](https://github.com/sphinx-doc/sphinx/issues/11694) | yellow / gray | 14:44:21 | Policy ambiguity | Old member comments ask which design to adopt. The stale signal fired. Confirm whether a 2023 design discussion is still a hold. [source 1](https://github.com/sphinx-doc/sphinx/issues/11694#issuecomment-1732237824) [source 2](https://github.com/sphinx-doc/sphinx/issues/11694#issuecomment-1746546287) |
| [YLW21](https://github.com/microsoft/TypeScript/issues/63380) | yellow / gray | 14:44:24 | Classifier gap / stale priority | A contributor asked to work on a fix and sought guidance in April. The classifier recognized only staleness. Confirm whether that claim is still active. [source 1](https://github.com/microsoft/TypeScript/issues/63380#issuecomment-4257893741) |
| [YLW23](https://github.com/expressjs/expressjs.com/issues/2636) | yellow / green | 14:44:26 | Classifier gap / conditional intent | The issue author conditionally volunteers in the body, and a Dec 28 contributor offers Playwright tests. Neither produced an ownership signal. [source 1](https://github.com/expressjs/expressjs.com/issues/2636#issuecomment-8147084558) |
| [YLW24](https://github.com/canonical/charmlint/issues/295) | yellow / gray | 14:45:38 | Classifier gap / attribution | PR #98 closed unmerged but has a timeline reference only. Its title and body do not cite this issue. Verify attribution before overriding staleness. [source 1](https://github.com/canonical/charmlint/pull/98) [source 2](https://github.com/canonical/charmlint/pull/94) |
| [GRY10](https://github.com/pytest-dev/pytest/issues/6674) | gray / red | 15:43:16 | Likely wrong label | PR #15644 explicitly describes work on part of this issue. It was open and predates the label. It appears relevant even without a verified closing link. [source 1](https://github.com/pytest-dev/pytest/pull/15644) |
| [GRY14](https://github.com/pytest-dev/pytest/issues/10521) | gray / red | 15:43:19 | Attribution needs review | Open PR #15759 describes a related truncation problem. The timeline reference alone does not establish whether its scope competes with the issue. [source 1](https://github.com/pytest-dev/pytest/pull/15759) |
| [GRY25](https://github.com/httpie/cli/issues/999999) | gray / gray | 15:43:50 | Expected negative control | Independent REST lookup confirmed HTTP 404 on the requested issue.  |
