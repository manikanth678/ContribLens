import { capture, issue } from "../fixtures";
import { accessible, checkIssue, expect, fits, input, respond, screenshot, submit, test } from "./harness";

for (const [name, width, height] of [
  ["desktop", 1440, 900], ["tablet", 768, 1024], ["mobile", 390, 844],
] as const) {
  test(`${name}: empty form, all four named states, light and dark contrast`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/");
    await expect(input(page)).toBeEmpty();
    await expect(submit(page)).toBeInViewport();
    await expect(page.getByRole("article")).toHaveCount(4);
    for (const state of ["Green", "Yellow", "Red", "Gray"]) {
      await expect(page.getByRole("heading", { name: state })).toBeVisible();
    }
    await screenshot(page, name);
    await accessible(page);
    await page.getByRole("radio", { name: "Dark" }).check();
    await accessible(page);
    await screenshot(page, `${name}-dark`);
  });
}

test("keyboard users can skip to the form, correct errors, investigate and clear", async ({ page }) => {
  await respond(page, { result: capture("yellow"), error: null });
  await page.goto("/");
  await page.keyboard.press("Tab");
  await expect(page.getByText("Skip to issue URL")).toBeFocused();
  // The skip link is in the initial HTML. React mounts the form asynchronously.
  await expect(input(page)).toBeEditable();
  await page.keyboard.press("Enter");
  await expect(input(page)).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(input(page)).toHaveAttribute("aria-invalid", "true");
  await expect(page.getByRole("alert")).toHaveText(/Enter a public/);
  await accessible(page);
  await input(page).fill(issue.url);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("article")).toContainText("Yellow");
  await expect(page.getByRole("status")).toContainText("Investigation finished");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Clear issue URL" })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(submit(page)).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: /Issue #23/ })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Shift+Tab");
  await expect(page.getByRole("button", { name: "Clear issue URL" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(input(page)).toBeFocused();
  await expect(input(page)).toBeEmpty();
  await expect(page.getByRole("heading", { name: "Status guide" })).toBeVisible();
});

test("help manages focus and System reacts to OS changes until explicitly overridden", async ({ page }) => {
  await page.goto("/");
  const system = page.getByRole("radio", { name: "System" });
  const help = page.getByRole("button", { name: "How it works" });
  await expect(system).toBeChecked();
  const background = () => page.locator("html").evaluate((node) => getComputedStyle(node).backgroundColor);
  const light = await background();
  await page.emulateMedia({ colorScheme: "dark" });
  expect(await background()).not.toBe(light);
  await help.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("button", { name: "Close help" })).toBeFocused();
  await accessible(page);
  await page.keyboard.press("Escape");
  await expect(help).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(system).toBeFocused();
  // Some native radio groups stop at either end instead of wrapping.
  await page.keyboard.press("ArrowLeft");
  await expect(page.getByRole("radio", { name: "Dark" })).toBeChecked();
  await page.keyboard.press("ArrowLeft");
  await expect(page.getByRole("radio", { name: "Light" })).toBeChecked();
  expect(await background()).toBe(light);
  await page.keyboard.press("Shift+Tab");
  await expect(help).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await accessible(page);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).not.toBeVisible();
  await expect(help).toBeFocused();
});

test("200% text fits narrow screens, including the header, help and expanded evidence", async ({ page }) => {
  const result = capture("yellow", {
    evidence_urls: [issue.url, ...[1, 2, 3, 4].map((id) => `${issue.url}#issuecomment-${id}`)],
  });
  await respond(page, { result, error: null });
  await page.goto("/");
  await page.addStyleTag({ content: ":root { font-size: 200%; }" });
  for (const width of [320, 360, 390, 480, 768]) {
    await page.setViewportSize({ width, height: 740 });
    await fits(page);
    const clipped = await page.locator(".nav, .card, .search").evaluateAll((nodes) =>
      nodes.filter((node) => node.scrollWidth > node.clientWidth + 1).map((node) => node.className));
    expect(clipped).toEqual([]);
  }
  await page.setViewportSize({ width: 320, height: 640 });
  await page.getByRole("button", { name: "How it works" }).click();
  const help = page.getByRole("dialog");
  await expect(help).toBeVisible();
  expect(await help.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  await page.keyboard.press("Escape");
  await checkIssue(page);
  const more = page.getByText("1 more source", { exact: true });
  await more.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("link", { name: /Comment #4/ })).toBeVisible();
  await fits(page);
});

test("long identities, many links and unbroken reasons reflow and can be expanded", async ({ page }) => {
  const repo = `${"a".repeat(39)}/${"b".repeat(100)}`;
  const url = `https://github.com/${repo}/issues/2147483647`;
  const evidence_urls = [url, ...Array.from({ length: 6 }, (_, i) => `https://github.com/other/${"x".repeat(100)}/pull/${i + 1}`)];
  const result = capture("red", {
    evidence_urls,
    reasons: Array.from({ length: 6 }, (_, i) => `Issue is assigned to ${"x".repeat(97)}${i}`),
  });
  await respond(page, { result, error: null });
  await page.goto("/");
  for (const width of [320, 360, 480, 680, 681, 900, 901, 1024, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await fits(page);
  }
  await checkIssue(page, url);
  await expect(page.getByRole("article")).toHaveAttribute("data-status", "red");
  await page.getByText("3 more sources").click();
  await page.getByText("2 more reasons").click();
  await expect(page.getByRole("article").getByRole("link")).toHaveCount(7);
  await expect(page.getByText(result.reasons[5] ?? "")).toBeVisible();
  for (const width of [320, 360, 480, 680, 681, 900, 901, 1024, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await fits(page);
  }
});
