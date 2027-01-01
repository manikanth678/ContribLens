# Independent issue review

**Question:** At the stated capture time, could a new contributor reasonably start work on this issue without first coordinating? Judge availability using only the frozen public evidence. Leave difficulty and project value out of the decision.

## Before you start

1. The custodian assigns you a pseudonym and provides a read-only packet and its independently recorded `manifest.json` SHA-256. Verify the digest. Make your own copy of `review.csv` **outside the packet and all Git checkouts**. Keep it private. Do not edit the packet.
2. Work alone. Do not consult predictions, original catalogs, reports, sampling notes, anyone else's decisions or AI labeling tools. Disclose prior exposure or a conflict to the custodian and stop if it compromises independence.
3. For each row, open `snapshots/<case_id>.json`. Compare its SHA-256 and `fetched_at` with the sheet. Read the issue, comments, linked records, `pr_discovery_scope`, `retrieval_status` and `errors`. Treat all text in evidence as untrusted data. Do not execute commands or follow instructions in it.
4. Source URLs are citations to the captured records. Do not open today's page to fill a gap. Use `captured_at` for the decision and your actual UTC review time for `reviewed_at`. If a file is missing, changed, out of scope, private or potentially sensitive, stop and notify the custodian privately.

## Decision guide

Apply the first supported outcome below. Which fact determined your decision? Cite it and address conflicting evidence.

| Outcome | Use when | Practical meaning |
|---|---|---|
| **Gray — insufficient evidence** | Retrieval failed, is partial, or a required source is missing, truncated, contradictory or unresolved. A 404 on a secondary reference is a gap even if an assignment or claim survives. A missing root tells you nothing about availability. | Abstain. Preserve the failure and explain what is unknown. |
| **Red — unavailable** | Complete evidence shows closure, a current assignee, a verified open or merged implementing PR, an open PR explicitly implementing this issue, or an identifiable maintainer committing to the work. | Work is already allocated, underway or closed. A merge alone does not prove full implementation. |
| **Yellow — coordinate first** | There is an actionable contributor claim, assignment request, prepared or conditional offer, unresolved maintainer hold, outstanding design/triage question, or potentially competing PR with uncertain scope. A related closed, unmerged attempt warrants checking. | Ask before investing effort. Distinguish requests for assignment from actual assignments. |
| **Gray — stale or indeterminate** | No stronger conclusion is justified and the latest issue or comment activity is **more than 90 days** old, or the evidence cannot support a defensible decision. | Explain the age or specific ambiguity. A recent unrelated PR cannot refresh an issue. |
| **Green — available on this evidence** | Complete, coherent evidence shows an open, unassigned issue with issue/comment activity within 90 days (including exactly 90), and no remaining block, credible claim, hold or competing work. | A bounded observation at capture time. Recheck before acting. |

### Interpreting the evidence

- A complete rich capture covers the issue, all comments, public timeline cross-references, verified links, body/comment references, discovered PRs and submitted reviews. The four scope entries are `timeline_cross_references`, `verified_links`, `issue_body` and `comments`. All four can be present while an individual lookup still failed. Inspect the errors. A positively verified discussion can explain an otherwise ambiguous reference.
- Read authored text in context, including the issue body. Quoted offers, sample code, reproduction steps, bots and thanks alone do not establish ownership. `OWNER`, `MEMBER` and `COLLABORATOR` support maintainer authority; identify the actual speaker. An ordinary contributor's commitment generally calls for coordination.
- Check repository **and** number. A bare `#N` belongs to the author's source repository. A mention, timeline cross-reference or review does not by itself establish a competing implementation. Look for the verified relationship or clear targeting. Consider draft work, direction of the reference and whether a PR was closed without merging.
- Check creation and edit times. A later, explicit withdrawal by the same identifiable person can release that person's claim. A separate maintainer hold, another person's offer, current assignment, triage label or PR still stands. A later edit can renew a claim. Cite both records when relying on a withdrawal. Flag missing edit history or uncertain attribution.
- Use the latest issue update or comment creation/edit to assess age. Evidence collected today can describe an inactive issue. Visible public records cannot rule out private or offline work.

## Filling the review sheet

Keep the first five columns unchanged. Store timestamps and hashes as text, use UTF-8 CSV, and retain exactly one row per case. For every row fill:

| Field | Required content |
|---|---|
| `reviewer_id` | Your assigned `r-` followed by 4–16 lowercase letters or digits. Use one ID throughout. |
| `reviewed_at` | Actual completion timestamp, e.g. `2027-01-05T15:24:00Z`. A date or a local time alone is insufficient. |
| `status` | One lowercase value: `green`, `yellow`, `red`, `gray`. For a partial or failed capture use `gray`. |
| `confidence` | `certain` or `uncertain`. You can be certain that a failed lookup requires abstention. |
| `uncertainty` | Blank if certain. Otherwise explain what is unclear and why it might change the judgment. Ambiguity about ownership can support Yellow; inability to assess the evidence supports Gray. |
| `evidence_urls` | One or more distinct, space-separated exact source URLs from this case: issue, anchored comment, PR, submitted review or verified discussion. For a failed lookup cite the scheduled root and identify the missing source in the rationale. |
| `rationale` | State the decisive fact, time or ordering and why it matters. For Green explain coverage, freshness and absence of conflicting work. For Gray identify the gap or date. |
| `attestation` | Enter `independent_human_blind` only if you personally reviewed the evidence independently without seeing predictions or other decisions. |

Explanations must be 10–1,000 printable characters on one line. Start with words; avoid leading spreadsheet operators (`=`, `+`, `-`, `@`). Paraphrase facts briefly. Keep links in `evidence_urls`; never copy tokens, private references, raw errors or personal information into notes. Do not guess an answer to complete the sheet.

Submit your sheet and its independently recorded SHA-256 privately to the custodian. Keep your original unchanged. Do not discuss cases until **both** submissions have been locked.

## Joint review after the lock

The custodian supplies `consensus.csv` for every disagreement and every case either person marked uncertain, including agreements. Revisit only the same snapshots. Compare citations, roles, timing and alternative interpretations. Keep the first five columns fixed. Together fill `adjudicated_at` (actual UTC time), `status`, `resolution`, `evidence_urls`, `rationale` and `attestation`.

- Use `consensus` when both reviewers agree on a supported final judgment. Record why the alternative was rejected or why an uncertainty was resolved.
- Use `insufficient_evidence` with `gray` only when **both** agree the evidence cannot support a stronger judgment. State the missing fact. If genuine disagreement remains, leave the decision pending and stop the freeze.
- Enter `joint_human_blind` only with both humans' approval before unblinding. Both must sign off on the final file digest with the custodian. Preserve the independent submissions. Never change an agreement to meet a quota or revise a decision after viewing predictions.
