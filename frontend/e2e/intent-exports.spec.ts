import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { reviewCard, signedIn, startRun } from "./helpers";

/** Intent and downloads (ADR-009 part C, T-89 to T-92). */

const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function expectNoViolations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(WCAG_TAGS).analyze();
  expect(violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length} nodes)`)).toEqual([]);
}

const downloads = (page: Page) => page.getByRole("navigation", { name: "Download the report" });

test.beforeEach(async ({ page }) => {
  await signedIn(page);
});

test("the new-run form offers a purpose and an audience, and passes the scan", async ({ page }) => {
  const purpose = page.getByRole("group", { name: "What is the report for? (optional)" });
  await expect(purpose.getByRole("radio")).toHaveCount(5);
  await expect(purpose.getByLabel("General report", { exact: true })).toBeChecked();
  await expectNoViolations(page);
});

test("a decision brief shapes the plan, is shown on the run, and offers every download", async ({ page }) => {
  await startRun(page, "Intent decision brief", { intent: "Decision brief", audience: "the clinic board", review: true });
  await expect(page.getByText("Purpose: Decision brief")).toBeVisible();
  await expect(page.getByText("For: the clinic board")).toBeVisible();
  const outline = reviewCard(page).getByLabel("Section 1", { exact: true });
  await expect(outline).toHaveValue("Answer");
  await reviewCard(page).getByRole("button", { name: "Approve and start research" }).click();
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();

  const links = downloads(page).getByRole("link");
  await expect(links).toHaveText(["PDF", "Markdown", "Excel", "Claims CSV"]);
  for (const [name, type] of [
    ["PDF", "application/pdf"],
    ["Excel", "spreadsheetml"],
    ["Claims CSV", "text/csv"],
  ]) {
    const href = (await downloads(page).getByRole("link", { name }).getAttribute("href")) ?? "";
    const response = await page.request.get(href);
    expect(response.status(), name).toBe(200);
    expect(response.headers()["content-type"], name).toContain(type);
  }
  await expectNoViolations(page);
});

test("a data analysis offers the spreadsheet first", async ({ page }) => {
  await startRun(page, "Intent data analysis", { intent: "Data analysis" });
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();
  await expect(downloads(page).getByRole("link")).toHaveText(["Excel", "PDF", "Markdown", "Claims CSV"]);
});

test("a note to the report writer is sent with the run and shown on it", async ({ page }) => {
  await page.getByLabel("Note to the report writer (optional)").fill("Include a short glossary.");
  await startRun(page, "Intent writer note", { review: true });
  await expect(page.getByText("Note to the writer: Include a short glossary.")).toBeVisible();
  await expectNoViolations(page);
});
