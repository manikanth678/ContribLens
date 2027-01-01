import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { endpoint } from "../../src/client";
import {
  parseEnvelope, parseIssue, parseSource, problemStatus, retrievals, statuses,
} from "../../src/contract";
import { capture, comment, failed, failure, issue, partial, pull } from "../fixtures";

const success = (result: unknown) => ({ result, error: null });

test("the route, request, response keys, enums and status mappings agree with the v1 OpenAPI document", () => {
  const spec = JSON.parse(readFileSync(new URL("../../../docs/openapi.json", import.meta.url), "utf8"));
  const op = spec.paths[endpoint].post;
  const input = op.requestBody.content["application/json"].schema;
  expect(op.operationId).toBe("investigateIssue");
  expect(input.required).toEqual(["url"]);
  expect(input.additionalProperties).toBe(false);
  expect(input.properties.url.maxLength).toBe(200);
  const schemas = spec.components.schemas;
  const result = capture("green");
  for (const [name, shape] of Object.entries({
    Success: success(result), Failure: failure("busy"), Investigation: result,
    CacheInfo: result.cache, Problem: failure("busy").error,
  })) {
    expect(schemas[name].additionalProperties).toBe(false);
    expect(schemas[name].required.sort()).toEqual(Object.keys(shape).sort());
    expect(Object.keys(schemas[name].properties).sort()).toEqual(Object.keys(shape).sort());
  }
  expect(schemas.Investigation.properties.status.enum).toEqual(statuses);
  expect(schemas.Investigation.properties.retrieval_status.enum).toEqual(retrievals);
  expect(schemas.Problem.properties.code.enum.sort()).toEqual(Object.keys(problemStatus).sort());
  for (const [status, res] of Object.entries(op.responses)) {
    const model = status === "200" ? "Success" : "Failure";
    expect(res).toMatchObject({ content: {
      "application/json": { schema: { $ref: `#/components/schemas/${model}` } },
    } });
  }
  for (const [code, http] of Object.entries(problemStatus)) {
    // Router-only errors are part of Problem but absent from this operation.
    if (code === "not_found" || code === "method_not_allowed") continue;
    expect(op.responses[http].description).toContain(`\`${code}\``);
  }
});

test("only a canonical, bounded GitHub issue can be submitted", () => {
  expect(parseIssue(issue.url)).toEqual(issue);
  const max = `${"A".repeat(39)}/${"b".repeat(100)}`;
  expect(parseIssue(`https://github.com/${max}/issues/2147483647`)?.repository).toBe(max);
  expect(parseIssue("https://github.com/A-b_1/a.b-c_d/issues/1")?.number).toBe("1");
  for (const url of [
    "", "acme/widget#23", ` ${issue.url}`, `${issue.url} `, `${issue.url}\n`,
    `${issue.url}/`, `${issue.url}?q=x`, comment, pull, issue.url.toUpperCase(),
    ...["http://github.com", "https://user:pass@github.com", "https://github.com:443",
      "https://github.com.example", "https://github.com\\@example.org",
    ].map((host) => `${host}/acme/widget/issues/23`),
    ...["0", "01", "-1", "1.0", "１", "2147483648"].map((n) => `https://github.com/a/b/issues/${n}`),
    ...["a/.", "a/..", "a/%2e", "-a/b", "a-/b", "a_/.github", `x${max}`, `${max}x`,
      `acme/github_pat_${"a".repeat(45)}`].map((repo) => `https://github.com/${repo}/issues/23`),
  ]) expect(parseIssue(url), url).toBeNull();
});

test("source labels preserve exact IDs, including large comment IDs and cross-repository PRs", () => {
  expect(parseSource(`${issue.url}#issuecomment-9007199254740993`)).toMatchObject({
    kind: "comment", id: "9007199254740993",
  });
  expect(parseSource("https://github.com/example/lib/pull/9")).toMatchObject({
    kind: "pull", repository: "example/lib", number: "9",
  });
  expect(parseSource(`${pull}#pullrequestreview-9`)?.kind).toBe("review");
  expect(parseSource("https://github.com/acme/widget/discussions/9")?.kind).toBe("discussion");
});

for (const status of statuses) {
  test(`accepts a complete ${status} capture and preserves the original time on a cache hit`, () => {
    const response = success(capture(status, { cache: { hit: true, expires_at: "2026-12-31T21:55:30.542100Z" } }));
    expect(parseEnvelope(response, 200, issue)).toEqual(response);
  });
}

test("accepts safe incomplete results in both success and error envelopes", () => {
  expect(parseEnvelope(success(partial), 200, issue)?.result).toEqual(partial);
  expect(parseEnvelope(failure("github_rate_limited", 45, partial), 429, issue)?.result).toEqual(partial);
  expect(parseEnvelope(failure("issue_unavailable", null, failed), 404, issue)?.result).toEqual(failed);
  expect(parseEnvelope(failure("busy", 1), 503, issue)?.result).toBeNull();
});

test("rejects contradictory status, cache and evidence combinations", () => {
  for (const bad of [
    { ...partial, status: "red" }, { ...partial, status: "green" },
    { ...partial, evidence_urls: [issue.url, pull] }, { ...partial, evidence_urls: [] },
    { ...partial, cache: { hit: true, expires_at: "2026-12-31T21:55:30Z" } },
    { ...partial, cache: { hit: false, expires_at: "2026-12-31T21:55:30Z" } },
    failed, capture("green", { cache: { hit: true, expires_at: null } }),
    capture("green", { cache: { hit: true, expires_at: "2026-12-31T21:53:30Z" } }),
    capture("green", { evidence_urls: [] }), capture("green", { evidence_urls: [pull] }),
  ]) expect(parseEnvelope(success(bad), 200, issue)).toBeNull();
  expect(parseEnvelope(failure("upstream_error", null, capture("green")), 502, issue)).toBeNull();
  expect(parseEnvelope(failure("issue_unavailable", null, { ...failed, evidence_urls: [issue.url] }), 404, issue)).toBeNull();
});

test("rejects redirects, untrusted origins, malformed anchors and unrelated issue identities", () => {
  for (const url of [
    "javascript:alert(1)", "https://github.com@evil.invalid/a/b/issues/7",
    "https://github.com/a/b/issues/23", "https://github.com/a/b/issues/23#issuecomment-3",
    "https://github.com/acme/widget/settings", `${pull}/files`, `${pull}?unsafe=1`,
    `${pull}#issuecomment-9`, `${issue.url}#pullrequestreview-77`, `${pull}\n`,
  ]) {
    const response = success(capture("green", { evidence_urls: [issue.url, url] }));
    expect(parseEnvelope(response, 200, issue), url).toBeNull();
  }
});

test("malformed responses fail closed before they can render a decision", () => {
  const green = capture("green");
  for (const bad of [
    undefined, null, [], {}, "green", { ...green, title: "extra" }, { ...green, status: "available" },
    { ...green, retrieval_status: "stale" }, { ...green, cache: { hit: false } },
    { ...green, cache: { hit: false, expires_at: "bad-date" } },
    ...["yesterday", "2026-02-29T00:00:00Z", "2027-01-01T24:00:00Z", "2026-01-15T12:13:14"]
      .map((fetched_at) => ({ ...green, fetched_at })),
    ...[null, [], [null], [{}], [""], ["   "], ["\u202ehidden"], [`ghp_${"x".repeat(36)}`]]
      .map((reasons) => ({ ...green, reasons })),
    { ...green, next_action: 3 }, { ...green, evidence_urls: [issue.url, 5] },
  ]) expect(parseEnvelope(success(bad), 200, issue)).toBeNull();
  expect(parseEnvelope({ result: green }, 200, issue)).toBeNull();
  expect(parseEnvelope(success(green), 500, issue)).toBeNull();
  expect(parseEnvelope(failure("busy", 3), 429, issue)).toBeNull();
  for (const wait of [0, -1, 1.5, "2"]) {
    expect(parseEnvelope({ result: null, error: { ...failure("busy").error, retry_after_seconds: wait } }, 503, issue)).toBeNull();
  }
});
