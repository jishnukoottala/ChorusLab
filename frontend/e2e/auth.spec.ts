import { expect, test } from "@playwright/test";
import { signIn, signedIn } from "./helpers";

test("signed-out visitors are sent to the login page", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Research Team" })).toBeVisible();
});

test("a wrong token is rejected with a clear message", async ({ page }) => {
  await signIn(page, "definitely-wrong");
  // Next.js also renders its own (empty) route announcer with role=alert, so narrow by text.
  await expect(page.getByRole("alert").filter({ hasText: "not accepted" })).toBeVisible();
  await expect(page).toHaveURL(/\/login$/);
});

test("the token lives in an httpOnly cookie that page scripts cannot read", async ({ page, context }) => {
  await signedIn(page);
  expect(await page.evaluate(() => document.cookie)).toBe("");
  const session = (await context.cookies()).find((c) => c.name === "rt_session");
  expect(session?.httpOnly).toBe(true);
  expect(session?.sameSite).toBe("Strict");
});

test("signing out ends the session", async ({ page }) => {
  await signedIn(page);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
});

test("the proxy refuses paths outside the run and system APIs", async ({ page }) => {
  await signedIn(page);
  const response = await page.request.get("/api/backend/auth/check");
  expect(response.status()).toBe(404);
});
