import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { openAdvanced, reviewCard, signedIn, startRun } from "./helpers";

/** WCAG 2.2 Level AA (plus the 2.0/2.1 rules it includes) via axe-core. */
const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function expectNoViolations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length} nodes)`)).toEqual([]);
}

test("login page has no WCAG 2.2 AA violations", async ({ page }) => {
  await page.goto("/login");
  await expectNoViolations(page);
});

test("dashboard has no WCAG 2.2 AA violations", async ({ page }) => {
  await signedIn(page);
  await expectNoViolations(page);
});

test("dashboard with the advanced site lists open has no WCAG 2.2 AA violations", async ({ page }) => {
  await signedIn(page);
  await openAdvanced(page);
  await expect(page.getByLabel("Only use these sites")).toBeVisible();
  await expectNoViolations(page);
});

test("run page with the empty allowed-sites notice has no WCAG 2.2 AA violations", async ({ page }) => {
  await signedIn(page);
  await startRun(page, "Accessibility empty allow list", { allow: "only-this-site.org" });
  await expect(page.getByRole("note").filter({ hasText: "found nothing on your allowed sites" })).toBeVisible();
  await expectNoViolations(page);
});

test("run page (plan review) has no WCAG 2.2 AA violations", async ({ page }) => {
  await signedIn(page);
  await startRun(page, "Accessibility plan review", { review: true });
  await expect(reviewCard(page)).toBeVisible();
  await expectNoViolations(page);
});

test("plan review with unsent edits, an added question and a budget warning has no WCAG 2.2 AA violations", async ({ page }) => {
  await signedIn(page);
  await startRun(page, "Accessibility plan review editing", { review: true, maxCost: "0.01" });
  const review = reviewCard(page);
  await review.getByRole("button", { name: "Add a question" }).click();
  await review.getByLabel("Question 3", { exact: true }).fill("Which vendors lead the market?");
  await review.getByLabel("Note to the planner (optional)").fill("focus on Europe");
  await expect(review.getByRole("note").filter({ hasText: "could cost more than the run's limit" })).toBeVisible();
  await expectNoViolations(page);
});

test("plan review after a planner round has no WCAG 2.2 AA violations", async ({ page }) => {
  await signedIn(page);
  await startRun(page, "Accessibility revised plan", { review: true });
  const review = reviewCard(page);
  await review.getByLabel("Note to the planner (optional)").fill("focus on Europe");
  await review.getByRole("button", { name: "Send changes to planner" }).click();
  await expect(review.getByText(/Plan review 1 of 3/)).toBeVisible();
  await expect(review.getByText("Updated by planner").first()).toBeVisible();
  await expectNoViolations(page);
});

test("run page (finished report) has no WCAG 2.2 AA violations", async ({ page }) => {
  await signedIn(page);
  await startRun(page, "Accessibility finished report");
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();
  await page.getByRole("region", { name: "Claim verification" }).locator("summary").first().click();
  await expect(page.getByRole("region", { name: "Claim verification" }).getByRole("link").first()).toBeVisible();
  await expectNoViolations(page);
});

test("the skip link jumps to the main content", async ({ page }) => {
  await signedIn(page);
  await page.goto("/"); // fresh load: keyboard focus starts at the top of the document
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to main content" })).toBeFocused();
});
