import { type Envelope, type Issue, parseEnvelope } from "./contract";

export const endpoint = "/v1/investigate";
// Allow the API's five-second body deadline and twenty-second lookup budget.
export const timeoutMs = 30_000;

export type Outcome = { wait: number } & (
  | { response: Envelope; failure: null }
  | { response: null; failure: "unavailable" | "timeout" | "invalid" | "throttled" }
);

function retrySeconds(header: string | null) {
  if (!header) return 0;
  if (/^\d+$/.test(header)) {
    const seconds = Number(header);
    return Number.isSafeInteger(seconds * 1000) ? seconds : 0;
  }
  const until = Date.parse(header);
  return Number.isFinite(until) ? Math.max(0, Math.ceil((until - Date.now()) / 1000)) : 0;
}

export async function investigate(issue: Issue, signal: AbortSignal): Promise<Outcome> {
  let wait = 0;
  try {
    const http = await fetch(endpoint, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ url: issue.url }),
      cache: "no-store",
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      referrerPolicy: "no-referrer",
      signal,
    });
    if (!http.ok) wait = retrySeconds(http.headers.get("Retry-After"));
    const json = http.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase() === "application/json";
    const value: unknown = json ? await http.json().catch(() => null) : null;
    signal.throwIfAborted();
    const response = parseEnvelope(value, http.status, issue);
    if (response) {
      wait = Math.max(wait, response.error?.retry_after_seconds ?? 0);
      return { response, failure: null, wait: wait || (http.status === 429 ? 60 : 0) };
    }
    // A proxy can return HTML, a blank body or an unrelated JSON error.
    // Never display its contents or leave an earlier result on screen.
    if (http.status === 429) return { response: null, failure: "throttled", wait: wait || 60 };
    const failure = http.status === 408 || http.status === 504 ? "timeout"
      : http.status >= 500 ? "unavailable" : "invalid";
    return { response: null, failure, wait };
  } catch {
    return { response: null, failure: signal.aborted ? "timeout" : "unavailable", wait };
  }
}
