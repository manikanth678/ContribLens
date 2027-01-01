import { endpoint } from "../../src/client";
import type { Envelope } from "../../src/contract";
import { accessible, checkIssue, devOrigin, expect, input, screenshot, test } from "./harness";

const cases = [
  [23, "green", "complete"],
  [24, "yellow", "complete"],
  [25, "red", "complete"],
  [26, "gray", "complete"],
  [27, "gray", "partial"],
  [28, "gray", "failed"],
] as const;

test("Vite → FastAPI → collector → classifier uses only local synthetic evidence", async ({ page }) => {
  test.setTimeout(60_000);
  await page.goto(devOrigin);
  await expect(page.getByText(/Synthetic demo/)).toBeVisible();
  const url = (number: number) => `https://github.com/acme/widget/issues/${number}`;
  const article = page.getByRole("article");
  let firstCheck: string | undefined;
  for (const [number, status, retrieval] of cases) {
    const response = page.waitForResponse(`${devOrigin}${endpoint}`);
    await checkIssue(page, url(number));
    const wire = await response;
    expect(wire.status()).toBe(number === 28 ? 404 : 200);
    expect(wire.headers()["cache-control"]).toBe("no-store");
    const { result }: Envelope = await wire.json();
    if (!result) throw new Error("Expected a capture from the local API");
    expect(result.status).toBe(status);
    expect(result.retrieval_status).toBe(retrieval);
    await expect(article).toHaveAttribute("data-status", status);
    await expect(article.getByRole("heading", { level: 2 })).toHaveText(`acme/widget #${number}`);
    await expect(article.locator("time")).toHaveAttribute("datetime", result.fetched_at);
    await expect(article.locator(".reasons li")).toHaveText(result.reasons);
    await expect(article.locator(".action p")).toHaveText(result.next_action);
    expect(await article.getByRole("link").evaluateAll((links) => links.map((a) => a.getAttribute("href"))))
      .toEqual(result.evidence_urls);
    expect(await page.content()).not.toContain("test-only-server-credential");
    if (number === 23) {
      firstCheck = result.fetched_at;
      await screenshot(page, "green");
      await input(page).press("Enter");
      await expect(article).toContainText("Cached result");
      await expect(article.locator("time")).toHaveAttribute("datetime", firstCheck);
    } else if (number === 24) {
      await expect(article).toContainText("expressed interest");
      await expect(article).toContainText("scope is unclear");
      await screenshot(page, "desktop-result");
      await page.setViewportSize({ width: 390, height: 844 });
      await screenshot(page, "mobile-result");
      await page.setViewportSize({ width: 768, height: 1024 });
      await screenshot(page, "tablet-result");
      await page.setViewportSize({ width: 1440, height: 900 });
    } else if (number === 25) {
      await expect(article).toContainText("Issue is assigned to maintainer");
      await expect(article).toContainText("GitHub links open PR");
      await expect(article.getByRole("link")).toHaveCount(4);
      await page.getByRole("radio", { name: "Dark" }).check();
      await screenshot(page, "red-dark");
      await page.getByRole("radio", { name: "Light" }).check();
    } else if (number === 26) {
      await expect(article).toContainText("104 days old");
      await screenshot(page, "stale");
    } else if (number === 27) {
      await expect(article).not.toContainText("assigned to");
      await expect(article.getByRole("link")).toHaveCount(1);
      await screenshot(page, "partial");
    } else {
      await expect(page.getByRole("alert")).toContainText("Issue unavailable");
      await expect(article.getByRole("link")).toHaveCount(0);
      await screenshot(page, "failed");
    }
  }
  // #28 is an unavailable root. The API revokes cached links for its entire
  // repository so a subsequent check must have a different capture time.
  await input(page).fill(url(23));
  await input(page).press("Enter");
  await expect(article).toHaveAttribute("data-status", "green");
  await expect(article).not.toContainText("Cached result");
  await expect(article.locator("time")).not.toHaveAttribute("datetime", firstCheck ?? "");
  await expect(page.getByRole("alert")).toHaveCount(0);
  await accessible(page);
});

test("production bundle can talk to the same offline API through the preview proxy", async ({ page }) => {
  await page.goto("/");
  await expect(input(page)).toBeEditable();
  await expect(page.getByText(/Synthetic demo/)).toHaveCount(0);
  const response = page.waitForResponse(`**${endpoint}`);
  await checkIssue(page);
  expect((await response).status()).toBe(200);
  await expect(page.getByRole("article")).toHaveAttribute("data-status", "green");
  await expect(page.getByRole("article")).toContainText("does not guarantee availability");
});
