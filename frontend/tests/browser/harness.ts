import { AxeBuilder } from "@axe-core/playwright";
import { expect, type Page, test as base } from "@playwright/test";
import { endpoint } from "../../src/client";
import { issue } from "../fixtures";

export { expect };
export const devOrigin = "http://127.0.0.1:5174";

export const test = base.extend({
  page: async ({ page, context, baseURL }, use) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.name));
    await context.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.origin === baseURL || url.origin === devOrigin) return route.continue();
      errors.push("Unexpected external browser request");
      return route.abort();
    });
    await use(page);
    expect(errors).toEqual([]);
  },
});

export const input = (page: Page) => page.getByRole("textbox", { name: "GitHub issue URL" });
export const submit = (page: Page) => page.getByRole("form").locator("button[type=submit]");

export async function checkIssue(page: Page, url = issue.url) {
  await input(page).fill(url);
  await submit(page).click();
}

export async function respond(page: Page, json: unknown, status = 200) {
  await page.route(`**${endpoint}`, (route) => route.fulfill({ status, json }));
}

export async function accessible(page: Page) {
  await page.evaluate(() => document.fonts.ready);
  const { violations, passes, incomplete } = await new AxeBuilder({ page }).analyze();
  test.info().annotations.push({
    type: "axe",
    description: JSON.stringify({
      passed: passes.length,
      violations: violations.length,
      needsReview: incomplete.map((rule) => rule.id),
    }),
  });
  expect(violations.map(({ id, nodes }) => ({
    id, nodes: nodes.map((node) => ({ target: node.target, summary: node.failureSummary })),
  }))).toEqual([]);
  expect(incomplete.map((rule) => rule.id), "Axe rules requiring manual review").toEqual([]);
}

export async function fits(page: Page) {
  await page.evaluate(() => document.fonts.ready);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

export async function screenshot(page: Page, name: string) {
  await fits(page);
  const engine = page.context().browser()?.browserType().name();
  const folder = engine === "chromium" ? "screenshots" : `screenshots/${engine}`;
  await page.screenshot({ path: `${folder}/${name}.png`, fullPage: true, animations: "disabled" });
}
