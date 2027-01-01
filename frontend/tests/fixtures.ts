import type { Investigation, Issue, Problem, Status } from "../src/contract";

export const issue: Issue = {
  url: "https://github.com/acme/widget/issues/23",
  repository: "acme/widget",
  number: "23",
};

export const comment = `${issue.url}#issuecomment-11`;
export const pull = "https://github.com/acme/widget/pull/5";

const reasons = {
  green: "No current assignment or competing contribution was observed in the checked evidence.",
  yellow: "A contributor expressed interest or reported work in progress.",
  red: "Issue is assigned to helper",
  gray: "Most recent evidence is 104 days old (threshold 90)",
};
const actions = {
  green: "Check the latest discussion and coordinate with maintainers before opening a PR.",
  yellow: "A contribution was offered. Confirm the contributor's plans before starting.",
  red: "Issue is assigned; pick a different issue.",
  gray: "Evidence is stale or incomplete; re-run retrieval or ask a maintainer.",
};

export function capture(status: Status, overrides: Partial<Investigation> = {}): Investigation {
  return {
    status,
    reasons: [reasons[status]],
    evidence_urls: status === "yellow" ? [issue.url, comment] : [issue.url],
    next_action: actions[status],
    retrieval_status: "complete",
    fetched_at: "2026-12-31T21:54:30.542100Z",
    cache: { hit: false, expires_at: null },
    ...overrides,
  };
}

export const partial = capture("gray", {
  retrieval_status: "partial",
  reasons: ["Evidence retrieval was partial; some sources could not be verified."],
  next_action: "Re-run retrieval with complete evidence before deciding.",
});
export const failed = capture("gray", {
  retrieval_status: "failed",
  reasons: ["The public GitHub issue is unavailable."],
  evidence_urls: [],
  next_action: "Re-run retrieval or fetch the issue manually.",
});

export function failure(code: Problem["code"], wait: number | null = null, result: Investigation | null = null) {
  return { error: { code, message: "Synthetic public error.", retry_after_seconds: wait }, result };
}
