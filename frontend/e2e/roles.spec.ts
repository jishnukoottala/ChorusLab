import { expect, test, type Page } from "@playwright/test";
import { reviewCard, signedIn } from "./helpers";

/**
 * A regular user's screens (ADR-011). The E2E stack signs in with an API token, which is the admin; here the API's
 * answers are replayed as the server shapes them for a user (`api/user_views.py`, tested in tests/api/test_roles.py):
 * the role from /system/me, and runs without mode, provider, limits or USD, with credits instead.
 */
type Json = Record<string, unknown>;

function asUser(run: Json): Json {
  const { usage, versions, review, followup, ...rest } = run;
  for (const key of ["mode", "llm_provider", "require_plan_approval", "limits"]) delete rest[key];
  const credits = (usd: unknown) => Math.round(Number(usd) * 1000) / 10;
  const estimate = (e: Json) => ({
    typical_credits: credits(e.typical_usd),
    high_credits: credits(e.high_usd),
    per_question_credits: credits(e.per_question_usd),
    spent_credits: credits(e.spent_usd),
    cap_credits: credits(e.cap_usd),
  });
  const out: Json = { ...rest, credits_used: credits((usage as Json).cost_usd) };
  if (review !== undefined) out.review = review ? { ...(review as Json), estimate: estimate((review as Json).estimate as Json) } : null;
  if (followup !== undefined) {
    const f = followup as Json | null;
    out.followup = f && { ...f, cap_usd: undefined, cap_credits: credits(f.cap_usd), estimate: f.estimate ? estimate(f.estimate as Json) : null };
  }
  if (versions !== undefined) {
    out.versions = (versions as Json[]).map((v) => {
      const copy = { ...v };
      delete copy.cost_usd;
      return copy;
    });
  }
  return out;
}

async function actAsUser(page: Page, requests: Json[] = []) {
  await page.route("**/api/backend/system/me", (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify({ role: "user", login: "friend", user_id: "gh:2002" }) }),
  );
  await page.route("**/api/backend/system/status", (route) => route.fulfill({ status: 403, body: "{}" }));
  await page.route(/\/api\/backend\/runs\/[0-9a-f-]+$/, async (route) => {
    const body = await (await route.fetch()).json();
    await route.fulfill({ contentType: "application/json", body: JSON.stringify(asUser(body)) });
  });
  await page.route("**/api/backend/runs?limit=50", async (route) => {
    const body = await (await route.fetch()).json();
    body.items = body.items.map(asUser);
    await route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
  });
  await page.route("**/api/backend/runs", async (route) => {
    if (route.request().method() === "POST") requests.push(route.request().postDataJSON() as Json);
    await route.continue();
  });
}

test("a user's form has no mode, provider or cost cap, and sends none of them", async ({ page }) => {
  const sent: Json[] = [];
  await actAsUser(page, sent);
  await signedIn(page);
  await expect(page.getByLabel("Research topic")).toBeVisible();
  await expect(page.getByText("Mode", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Model provider")).toHaveCount(0);
  await expect(page.getByLabel("Cost cap in USD (optional)")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Spend ceilings" })).toHaveCount(0);
  await expect(page.getByText("The run pauses after planning")).toBeVisible();

  await page.getByLabel("Research topic").fill("A user's research topic");
  await page.getByRole("button", { name: "Start research" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "A user's research topic" })).toBeVisible();
  expect(sent).toHaveLength(1);
  expect(Object.keys(sent[0]).sort()).toEqual(["topic"]);

  // The plan review shows credits, never USD.
  const review = reviewCard(page);
  await expect(review.getByRole("group", { name: "Credits" })).toContainText(/Estimated \d+ credits? to \d+ credits?/);
  await expect(review).not.toContainText("$");
  await review.getByRole("button", { name: "Approve and start research" }).click();

  // No trace, no budget meters: the current step in plain words, then the report.
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Progress" })).toContainText("Finished");
  await expect(page.getByRole("region", { name: "Live trace" })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Budget" })).toHaveCount(0);
  await expect(page.getByText(/Used \d+(\.\d)? credits?/)).toBeVisible();
  await expect(page.getByText("Multi-agent", { exact: true })).toHaveCount(0);
  await expect(page.getByText(/^Provider:/)).toHaveCount(0);

  await page.getByRole("link", { name: "← All runs" }).click();
  const runs = page.getByRole("region", { name: "Recent runs" });
  await expect(runs.getByRole("columnheader", { name: "Credits" })).toBeVisible();
  await expect(runs.getByRole("columnheader", { name: "Mode" })).toHaveCount(0);
  await expect(runs).not.toContainText("$");
});

test("the admin keeps mode, provider, cost cap, spend ceilings and the live trace", async ({ page }) => {
  await signedIn(page);
  await expect(page.getByLabel("Model provider")).toBeVisible();
  await expect(page.getByLabel("Cost cap in USD (optional)")).toBeVisible();
  await expect(page.getByLabel("Single-agent baseline")).toBeVisible();
  await expect(page.getByRole("region", { name: "Spend ceilings" })).toBeVisible();
});

async function userWithCredits(page: Page, available: number) {
  const credits = { balance: available, reserved: 0, available, min_run: 10, max_run: 30, typical_run: [13, 23] };
  await page.route("**/api/backend/system/me", (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify({ role: "user", login: "friend", user_id: "gh:2002", credits }) }),
  );
  await page.route("**/api/backend/system/status", (route) => route.fulfill({ status: 403, body: "{}" }));
}

test("a user chooses the most a run may spend in credits, with the rules shown beside the field", async ({ page }) => {
  await userWithCredits(page, 42.5);
  const sent: Json[] = [];
  await page.route("**/api/backend/runs", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    sent.push(route.request().postDataJSON() as Json);
    // The server's own answer when credits are short (tested in tests/api/test_credits.py).
    await route.fulfill({
      status: 402,
      contentType: "application/json",
      body: JSON.stringify({ code: "insufficient_credits", detail: "This needs at least 20 credits and you have 15. Ask the admin to add more." }),
    });
  });
  await signedIn(page);
  await expect(page.getByText("You have 42.5 credits available. A typical run uses 13 to 23 credits.")).toBeVisible();
  const cap = page.getByLabel("Most this run may spend (credits)");
  await expect(cap).toHaveValue("30");
  await page.getByLabel("Research topic").fill("A paid research topic");
  await cap.fill("5");
  await expect(page.getByText("You have to spend at least 10 credits for a run.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start research" })).toBeDisabled();
  await cap.fill("31");
  await expect(page.getByText("A run can use at most 30 credits.")).toBeVisible();
  await cap.fill("20");
  await page.getByRole("button", { name: "Start research" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "This needs at least 20 credits and you have 15." })).toBeVisible();
  expect(sent).toHaveLength(1);
  expect(sent[0]).toEqual({ topic: "A paid research topic", credit_cap: 20 });
});

test("a user out of credits is told to ask the admin instead of a start button", async ({ page }) => {
  await userWithCredits(page, 4.2);
  await signedIn(page);
  await expect(page.getByText("You are out of credits (4.2 credits available). Ask the admin to add more.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start research" })).toHaveCount(0);
  await expect(page.getByLabel("Most this run may spend (credits)")).toHaveCount(0);
});
