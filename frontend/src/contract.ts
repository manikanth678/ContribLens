// v1 public wire format. Keep the server's evidence records and decision rules
// out of the browser. The contract tests compare these shapes with OpenAPI.
export const statuses = ["green", "yellow", "red", "gray"] as const;
export const retrievals = ["complete", "partial", "failed"] as const;
export type Status = (typeof statuses)[number];
export type Retrieval = (typeof retrievals)[number];

export interface Investigation {
  status: Status;
  reasons: string[];
  evidence_urls: string[];
  next_action: string;
  retrieval_status: Retrieval;
  fetched_at: string;
  cache: { hit: boolean; expires_at: string | null };
}

export const problemStatus = {
  invalid_json: 400,
  not_found: 404,
  issue_unavailable: 404,
  method_not_allowed: 405,
  request_timeout: 408,
  body_too_large: 413,
  unsupported_media_type: 415,
  invalid_request: 422,
  rate_limited: 429,
  github_rate_limited: 429,
  internal_error: 500,
  upstream_error: 502,
  not_ready: 503,
  busy: 503,
  upstream_timeout: 504,
} as const;

export interface Problem {
  code: keyof typeof problemStatus;
  message: string;
  retry_after_seconds: number | null;
}

export type Envelope =
  | { result: Investigation; error: null }
  | { result: Investigation | null; error: Problem };

export interface Issue {
  url: string;
  repository: string;
  number: string;
}

// Match the original spelling before any URL parser can strip whitespace,
// resolve dot segments, decode escapes or silently discard a port.
const record = /^https:\/\/github\.com\/([A-Za-z0-9](?:[A-Za-z0-9_-]{0,37}[A-Za-z0-9])?)\/([A-Za-z0-9_.-]{1,100})\/(issues|pull|discussions)\/([1-9]\d{0,18})(?:#(issuecomment|pullrequestreview)-([1-9]\d*))?$/;
const credential = /(?:gh[pousr]_|github_pat_)[\w-]{36,}/i;

export function containsCredentials(value: string) {
  return credential.test(value) || /:\/\/[^/?#\s]*@|[?&#](?:access_token|token|password)=/i.test(value);
}

export function parseSource(url: string) {
  const match = record.exec(url);
  if (!match || credential.test(url)) return null;
  const [, owner, repo, path, number, anchor, id] = match;
  if (!number || repo === "." || repo === "..") return null;
  const repository = `${owner}/${repo}`;
  if (path === "issues") {
    if (anchor === "pullrequestreview") return null;
    return { repository, number, kind: id ? "comment" : "issue", id } as const;
  }
  if (path === "pull") {
    if (anchor === "issuecomment") return null;
    return { repository, number, kind: id ? "review" : "pull", id } as const;
  }
  return anchor ? null : { repository, number, kind: "discussion", id } as const;
}

export function parseIssue(url: string): Issue | null {
  if (url.length > 200) return null;
  const source = parseSource(url);
  if (source?.kind !== "issue" || Number(source.number) > 2147483647) return null;
  return { url, repository: source.repository, number: source.number };
}

function fields(value: unknown, names: string[]): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    && Object.keys(value).length === names.length && names.every((key) => Object.hasOwn(value, key));
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "" && !containsCredentials(value)
    && !/[\p{Cc}\p{Bidi_Control}]/u.test(value);
}

function timestamp(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const date = /^(\d{4}-\d\d-\d\d)T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.exec(value);
  return !!date && Number.isFinite(Date.parse(value))
    && new Date(`${date[1]}T00:00:00Z`).toISOString().startsWith(`${date[1]}T`);
}

function report(value: unknown, issue: Issue): value is Investigation {
  if (!fields(value, [
    "status", "reasons", "evidence_urls", "next_action", "retrieval_status", "fetched_at", "cache",
  ])) return false;
  const { status, reasons, evidence_urls: urls, retrieval_status: retrieval, cache } = value;
  if (!statuses.some((item) => item === status) || !retrievals.some((item) => item === retrieval)
    || !Array.isArray(reasons) || !reasons.length || !reasons.every(text)
    || !Array.isArray(urls) || !text(value.next_action) || !timestamp(value.fetched_at)
    || !fields(cache, ["hit", "expires_at"]) || typeof cache.hit !== "boolean") return false;

  const expiry = cache.expires_at;
  if (expiry !== null && (!timestamp(expiry) || Date.parse(expiry) <= Date.parse(value.fetched_at))) return false;
  if (cache.hit && expiry === null) return false;

  // A response for a different issue, or one missing its root, must never
  // attach an availability indication to the URL submitted by the user.
  const root = issue.url.toLowerCase();
  if (retrieval !== "complete") {
    if (status !== "gray" || cache.hit || expiry !== null) return false;
    if (retrieval === "failed") return urls.length === 0;
    return urls.length === 1 && text(urls[0]) && parseIssue(urls[0])?.url.toLowerCase() === root;
  }
  return urls.some((url) => text(url) && url.toLowerCase() === root)
    && urls.every((url) => {
      const source = text(url) && parseSource(url);
      if (!source) return false;
      return (source.kind !== "issue" && source.kind !== "comment")
        || url.split("#")[0]?.toLowerCase() === root;
    });
}

function problem(value: unknown, http: number): value is Problem {
  if (!fields(value, ["code", "message", "retry_after_seconds"])) return false;
  const wait = value.retry_after_seconds;
  return Object.entries(problemStatus).some(([code, status]) => code === value.code && status === http)
    && text(value.message)
    && (wait === null || (typeof wait === "number" && Number.isSafeInteger(wait) && wait >= 1));
}

export function parseEnvelope(value: unknown, http: number, issue: Issue): Envelope | null {
  if (!fields(value, ["result", "error"])) return null;
  const { result, error } = value;
  if (http === 200) {
    return error === null && report(result, issue) && result.retrieval_status !== "failed"
      ? { result, error } : null;
  }
  if (!problem(error, http)) return null;
  if (result !== null && (!report(result, issue) || result.status !== "gray")) return null;
  return { result, error };
}
