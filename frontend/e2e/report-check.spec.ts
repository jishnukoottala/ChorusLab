import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { signedIn, startRun } from "./helpers";

/** The report check / evidence panel (ADR-009 part B, T-86). The fake checker calls every question answered. */

const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function expectNoViolations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length} nodes)`)).toEqual([]);
}

const panel = (page: Page) => page.getByRole("region", { name: "Report check" });

test.beforeEach(async ({ page }) => {
  await signedIn(page);
});

test("a finished report shows question status first, flagged claims, and the source mix", async ({ page }) => {
  await startRun(page, "Report check happy path");
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();
  const check = panel(page);
  await expect(check.getByText("2 of 2 questions answered.", { exact: true })).toBeVisible();
  await expect(check.getByText(/not yet calibrated against human labels/)).toBeVisible();
  const questions = check.getByRole("list", { name: "Research questions and their status" });
  await expect(questions.getByRole("listitem")).toHaveCount(2);
  await expect(questions.getByText("Answered").first()).toBeVisible();
  await expect(check.getByText("No claim is flagged.")).toBeVisible();
  await expect(check.getByText(/^\d+ sources?: \d+ unrated\. \d+ undated\.$/)).toBeVisible(); // fake pages: unlisted, no date
  // The same check is in the report itself (and so in the Markdown download).
  const report = page.getByRole("region", { name: "Report", exact: true });
  await expect(report.getByRole("heading", { name: "Report check" })).toBeVisible();
  await expectNoViolations(page);

  await check.getByText("Each source's type, rating and date").click();
  await expect(check.getByText(/Unknown, rated unrated, date unknown/).first()).toBeVisible();
  const claimLink = questions.getByRole("link").first();
  const target = (await claimLink.getAttribute("href")) ?? "";
  await claimLink.click();
  await expect(page).toHaveURL(new RegExp(`${target}$`));
  await expect(page.locator(target)).toBeInViewport();
  await expectNoViolations(page);
});

test("a follow-up round ends with a new check that lists the new question", async ({ page }) => {
  await startRun(page, "Report check after a follow-up");
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Not what I needed" }).click();
  const form = page.getByRole("region", { name: "What is missing?" });
  await form.getByLabel("Missing question 1", { exact: true }).fill("What does it cost?");
  await form.getByRole("button", { name: "Plan the follow-up" }).click();
  const gap = page.getByRole("region", { name: "Review the follow-up plan" });
  await gap.getByRole("button", { name: "Approve and research" }).click();
  await expect(gap).toBeHidden();
  await expect(page.getByLabel("Version")).toHaveValue("2");
  await expect(panel(page).getByText("3 of 3 questions answered.", { exact: true })).toBeVisible();
  await expect(panel(page).getByText("What does it cost?")).toBeVisible();
});
