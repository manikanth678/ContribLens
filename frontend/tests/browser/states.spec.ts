import { endpoint, timeoutMs } from "../../src/client";
import { type Investigation, statuses } from "../../src/contract";
import { capture, failure, issue, partial, pull } from "../fixtures";
import { accessible, checkIssue, expect, input, respond, screenshot, submit, test } from "./harness";

const ok = (result: Investigation) => ({ result, error: null });
const routePattern = `**${endpoint}`;

for (const status of statuses) {
  test(`mocked ${status} report: accessible evidence and action in both themes`, async ({ page }) => {
    const result = capture(status);
    await respond(page, ok(result));
    await page.goto("/");
    await checkIssue(page);
    const report = page.getByRole("article", { name: "acme/widget #23" });
    await expect(report).toHaveAttribute("data-status", status);
    await expect(report.locator(".reasons li")).toHaveText(result.reasons);
    await expect(report.locator(".action p")).toHaveText(result.next_action);
    await expect(report.getByRole("link", { name: /Issue #23/ })).toHaveAttribute("href", issue.url);
    await accessible(page);
    await page.setViewportSize({ width: 375, height: 812 });
    await page.getByRole("radio", { name: "Dark" }).check();
    await accessible(page);
  });
}

test("conflicting evidence stays in API order and a cross-repository reference keeps its identity", async ({ page }) => {
  const other = "https://github.com/other/project/pull/127";
  const result = capture("yellow", {
    reasons: ["A contributor requested assignment.", "Open PR other/project#127 mentions the issue; its scope is unclear."],
    evidence_urls: [issue.url, other, `${issue.url}#issuecomment-378`, `${other}#pullrequestreview-42`],
  });
  await respond(page, ok(result));
  await page.goto("/");
  await checkIssue(page);
  await expect(page.locator(".report")).toHaveAttribute("data-status", "yellow");
  await expect(page.locator(".reasons li")).toHaveText(result.reasons);
  const pr = page.getByRole("link", { name: /Pull request #127/ });
  await expect(pr).toContainText("other/project");
  await expect(pr).toHaveAttribute("href", other);
  await expect(pr).toHaveAttribute("rel", "noopener noreferrer");
  await expect(page.getByRole("link", { name: /Review #42/ })).toHaveAttribute("href", `${other}#pullrequestreview-42`);
});

test("an invalid URL stays local; only the validated URL crosses the HTTP boundary", async ({ page, context }) => {
  const requests: string[] = [];
  const logs: string[] = [];
  page.on("console", (message) => logs.push(message.text()));
  await page.route(routePattern, (route) => {
    const request = route.request();
    expect(request.method()).toBe("POST");
    expect(new URL(request.url()).pathname).toBe(endpoint);
    expect(request.headers()["content-type"]).toBe("application/json");
    expect(request.headers().authorization).toBeUndefined();
    expect(request.headers().referer).toBeUndefined();
    expect(request.headers().cookie).toBeUndefined();
    requests.push(request.postData() ?? "");
    return route.fulfill({ json: ok(capture("green")) });
  });
  await page.goto("/");
  const start = page.url();
  await context.addCookies([{ name: "example", value: "test-only", url: start }]);
  for (const url of ["", pull, "https://example.org/acme/widget/issues/1", ` ${issue.url}`, `${issue.url}?token=test-only`]) {
    await input(page).fill(url);
    await submit(page).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(input(page)).toBeFocused();
    await expect(input(page)).toHaveAttribute("aria-invalid", "true");
  }
  for (const secret of ["https://name:test-only@github.com/org/repo/issues/1", `github_pat_${"x".repeat(50)}`]) {
    await input(page).fill(secret);
    await expect(input(page)).toBeEmpty();
    await expect(page.getByRole("alert")).toContainText("Remove any credentials");
    expect(await page.content()).not.toContain(secret);
  }
  expect(requests).toEqual([]);
  await checkIssue(page);
  await expect(page.locator(".report")).toBeVisible();
  expect(requests).toEqual([JSON.stringify({ url: issue.url })]);
  expect(page.url()).toBe(start);
  expect(logs.join("")).not.toContain("test-only");
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
  await input(page).fill(pull);
  await expect(page.locator(".report")).toHaveCount(0);
  await submit(page).click();
  await expect(page.getByRole("alert")).toContainText("https://github.com/owner/repo/issues/123");
  await screenshot(page, "invalid");
});

test("submission is exclusive, indeterminate and respects reduced motion", async ({ page }) => {
  let count = 0;
  let release = () => {};
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route(routePattern, async (route) => {
    count++;
    await pending;
    await route.fulfill({ json: ok(capture("red")) });
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await input(page).fill(issue.url);
  await page.getByRole("form").evaluate((form: HTMLFormElement) => {
    form.requestSubmit();
    form.requestSubmit();
  });
  await expect.poll(() => count).toBe(1);
  await expect(input(page)).not.toBeEditable();
  await expect(submit(page)).toBeDisabled();
  await expect(page.getByRole("status")).toContainText("Checking public GitHub activity");
  await expect(page.getByRole("article")).toHaveCount(0);
  await input(page).press("Enter");
  await expect(page.locator(".primary svg")).toHaveCSS("animation-name", "none");
  expect(await page.locator(".progress").evaluate((el) => getComputedStyle(el, "::after").animationName)).toBe("none");
  await accessible(page);
  await screenshot(page, "loading");
  release();
  await expect(page.locator(".report")).toHaveAttribute("data-status", "red");
  expect(count).toBe(1);
});

for (const [code, http, title] of [
  ["not_ready", 503, "API setup required"],
  ["upstream_timeout", 504, "Investigation timed out"],
  ["upstream_error", 502, "GitHub data unavailable"],
  ["internal_error", 500, "API unavailable"],
  ["invalid_request", 422, "Request rejected"],
  ["issue_unavailable", 404, "Issue unavailable"],
] as const) {
  test(`${http} ${code}: clear the old Green and allow an explicit retry`, async ({ page }) => {
    let count = 0;
    await page.route(routePattern, (route) => {
      count++;
      if (count === 2) return route.fulfill({ status: http, json: failure(code) });
      return route.fulfill({ json: ok(capture(count === 1 ? "green" : "red")) });
    });
    await page.goto("/");
    await checkIssue(page);
    await expect(page.locator(".report")).toHaveAttribute("data-status", "green");
    await submit(page).click();
    await expect(page.getByRole("alert")).toContainText(title);
    await expect(page.locator(".report")).toHaveCount(0);
    await expect(page.getByRole("status")).not.toContainText("green");
    await expect(input(page)).toHaveValue(issue.url);
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(page.locator(".report")).toHaveAttribute("data-status", "red");
    await expect(page.getByRole("alert")).toHaveCount(0);
    expect(count).toBe(3);
  });
}

test("HTTP and connection failures never display earlier, malformed or untrusted responses", async ({ page }) => {
  const green = capture("green");
  const cases = [
    { json: { result: null, error: null } },
    { json: ok({ ...partial, status: "green" }) },
    { json: ok({ ...green, evidence_urls: [issue.url, "javascript:alert('unsafe')"] }) },
    { json: ok({ ...green, fetched_at: "unsafe" }) },
    { json: { result: green, error: failure("busy").error } },
    { body: "{unsafe", contentType: "application/json" },
    { body: "<h1>unsafe</h1>", contentType: "text/html" },
    { status: 503, contentType: "text/plain", body: "unsafe" },
    { status: 502, json: ok(green) },
  ];
  let n = 0;
  await page.route(routePattern, (route) => {
    if (n++ === 0) return route.fulfill({ json: ok(green) });
    const reply = cases[n - 2];
    return reply ? route.fulfill(reply) : route.abort("connectionrefused");
  });
  await page.goto("/");
  await checkIssue(page);
  await expect(page.locator(".report")).toHaveAttribute("data-status", "green");
  for (const item of [...cases, { status: 503 }]) {
    await submit(page).click();
    await expect(submit(page)).toBeEnabled();
    await expect(page.getByRole("alert")).toContainText(item.status ? "API unavailable" : "Unexpected API response");
    await expect(page.locator(".report")).toHaveCount(0);
    await expect(page.locator("body")).not.toContainText("unsafe");
  }
  expect(n).toBe(cases.length + 2);
  await accessible(page);
  await screenshot(page, "outage");
});

for (const [code, http, header, seconds] of [
  ["github_rate_limited", 429, 5, 2], ["rate_limited", 429, 2, 5], ["busy", 503, 5, null],
] as const) {
  test(`${code}: honor the longer cooldown across edits, with no automatic request`, async ({ page }) => {
    await page.clock.install({ time: new Date("2027-01-01T12:00:00Z") });
    await page.clock.pauseAt(new Date("2027-01-01T12:01:00Z"));
    let requests = 0;
    await page.route(routePattern, (route) => {
      if (++requests > 1) return route.fulfill({ json: ok(capture("yellow")) });
      const result = code === "github_rate_limited" ? partial : null;
      return route.fulfill({ status: http, headers: { "Retry-After": `${header}` }, json: failure(code, seconds, result) });
    });
    await page.goto("/");
    await checkIssue(page);
    await expect(page.getByRole("timer")).toHaveText("Retry in 5 seconds.");
    await expect(submit(page)).toBeDisabled();
    await expect(page.getByRole("alert")).toContainText(code === "busy" ? "busy" : "rate limit", { ignoreCase: true });
    if (code === "github_rate_limited") {
      await expect(page.locator(".report")).toHaveAttribute("data-status", "gray");
      await expect(page.locator(".report")).toContainText("Partial retrieval");
      await expect(page.locator(".report a")).toHaveCount(1);
    } else {
      await expect(page.locator(".report")).toHaveCount(0);
    }
    await input(page).fill(`${issue.url}4`);
    await input(page).press("Enter");
    await page.clock.runFor(4000);
    await expect(submit(page)).toBeDisabled();
    await expect(page.getByRole("timer")).toHaveText("Retry in 1 second.");
    await page.clock.runFor(2000);
    await expect(submit(page)).toBeEnabled();
    expect(requests).toBe(1);
    await checkIssue(page);
    await expect(page.locator(".report")).toHaveAttribute("data-status", "yellow");
    expect(requests).toBe(2);
  });
}

test("a throttled partial report announces the problem, wait and remaining evidence", async ({ page }) => {
  // Run axe with real browser timers, independently of the frozen countdown tests.
  await respond(page, failure("github_rate_limited", 60, partial), 429);
  await page.goto("/");
  await checkIssue(page);
  await expect(page.getByRole("alert")).toContainText("GitHub rate limit reached");
  await expect(page.getByRole("timer")).toBeVisible();
  await expect(page.locator(".report")).toContainText("Partial retrieval");
  await screenshot(page, "rate-limited");
  await accessible(page);
});

test("a non-JSON 429 still enforces the proxy's Retry-After", async ({ page }) => {
  await page.clock.install({ time: new Date("2027-01-01T12:00:00Z") });
  await page.clock.pauseAt(new Date("2027-01-01T12:01:00Z"));
  await page.route(routePattern, (route) => route.fulfill({
    status: 429, headers: { "Retry-After": "Fri, 01 Jan 2027 12:01:15 GMT" }, body: "proxy-details",
  }));
  await page.goto("/");
  await checkIssue(page);
  await expect(page.getByRole("timer")).toHaveText("Retry in 15 seconds.");
  await expect(page.getByRole("alert")).not.toContainText("proxy-details");
  await expect(submit(page)).toBeDisabled();
  await page.clock.fastForward(16_000);
  await expect(submit(page)).toBeEnabled();
});

test("a 429 without a usable cooldown defaults to a minute and waits for manual retry", async ({ page }) => {
  await page.clock.install({ time: new Date("2027-01-01T12:00:00Z") });
  await page.clock.pauseAt(new Date("2027-01-01T12:01:00Z"));
  let count = 0;
  await page.route(routePattern, (route) => ++count === 1
    ? route.fulfill({ status: 429, headers: { "Retry-After": "unknown" }, json: failure("rate_limited") })
    : route.fulfill({ json: ok(capture("yellow")) }));
  await page.goto("/");
  await checkIssue(page);
  await expect(page.getByRole("timer")).toHaveText("Retry in 1m 0s.");
  await page.clock.fastForward(59_000);
  await expect(submit(page)).toBeDisabled();
  await page.clock.fastForward(1_000);
  await expect(submit(page)).toBeEnabled();
  expect(count).toBe(1);
  await submit(page).click();
  await expect(page.locator(".report")).toHaveAttribute("data-status", "yellow");
  expect(count).toBe(2);
});

test("an unresponsive backend times out in the browser, releases the lock and permits retry", async ({ page }) => {
  await page.clock.install();
  let count = 0;
  await page.route(routePattern, (route) => {
    if (++count === 1) return;
    return route.fulfill({ json: ok(partial) });
  });
  await page.goto("/");
  await checkIssue(page);
  await expect.poll(() => count).toBe(1);
  await expect(submit(page)).toBeDisabled();
  await page.clock.fastForward(timeoutMs + 1);
  await expect(page.getByRole("alert")).toContainText("Investigation timed out");
  await expect(page.locator(".report")).toHaveCount(0);
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.locator(".report")).toContainText("Partial retrieval");
  expect(count).toBe(2);
});
