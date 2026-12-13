import { expect, type Page } from "@playwright/test";

export const E2E_TOKEN = "e2e-token";

export async function signIn(page: Page, token = E2E_TOKEN) {
  await page.goto("/login");
  await page.getByLabel("API token").fill(token);
  await page.getByRole("button", { name: "Sign in" }).click();
}

export async function signedIn(page: Page) {
  await signIn(page);
  await expect(page.getByRole("heading", { name: "Research runs" })).toBeVisible();
}

/** Open the "Advanced" section of the new-run form (a native disclosure). */
export async function openAdvanced(page: Page) {
  await page.getByText("Advanced: choose which sites to use").click();
}

export const reviewCard = (page: Page) => page.getByRole("region", { name: "Review the research plan" });

/** Approve the plan exactly as shown and wait for the review card to go. */
export async function approvePlan(page: Page) {
  const review = reviewCard(page);
  await review.getByRole("button", { name: "Approve and start research" }).click();
  await expect(review).toBeHidden();
}

/**
 * Submit the dashboard form and land on the run page. A multi-agent run always pauses for plan review (ADR-008):
 * unless `review` is set (the test is about the review itself), the plan is approved as shown so the run goes on.
 */
export async function startRun(
  page: Page,
  topic: string,
  options: {
    review?: boolean;
    single?: boolean;
    provider?: string;
    allow?: string;
    block?: string;
    maxCost?: string;
    intent?: string; // the radio's label, e.g. "Decision brief"
    audience?: string;
  } = {},
) {
  await page.getByLabel("Research topic").fill(topic);
  if (options.intent) await page.getByLabel(options.intent, { exact: true }).check();
  if (options.audience) await page.getByLabel("Who will read it? (optional)").fill(options.audience);
  if (options.allow || options.block) await openAdvanced(page);
  if (options.allow) await page.getByLabel("Only use these sites").fill(options.allow);
  if (options.block) await page.getByLabel("Never use these sites").fill(options.block);
  if (options.single) await page.getByLabel("Single-agent baseline").check();
  if (options.provider) await page.getByLabel("Model provider").selectOption(options.provider);
  if (options.maxCost) await page.getByLabel("Cost cap in USD (optional)").fill(options.maxCost);
  await page.getByRole("button", { name: "Start research" }).click();
  await expect(page.getByRole("heading", { level: 1, name: topic })).toBeVisible();
  if (!options.single) await expect(reviewCard(page)).toBeVisible();
  if (!options.single && !options.review) await approvePlan(page);
}

/** Record Content-Security-Policy violations in the page so a test can assert there were none. */
export async function watchForCspViolations(page: Page) {
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as { __csp: string[] }).__csp = seen;
    document.addEventListener("securitypolicyviolation", (event) => {
      seen.push(`${event.violatedDirective} blocked ${event.blockedURI || "inline"}`);
    });
  });
}

export const cspViolations = (page: Page) => page.evaluate(() => (window as unknown as { __csp: string[] }).__csp);
