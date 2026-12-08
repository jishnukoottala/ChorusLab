import { expect, test, type Page } from "@playwright/test";
import { E2E_TOKEN, cspViolations as violations, signedIn, startRun, watchForCspViolations } from "./helpers";

test.describe("Content-Security-Policy", () => {
  test("pages carry a strict policy with a fresh nonce on every request", async ({ request }) => {
    const first = (await request.get("/login")).headers()["content-security-policy"];
    const second = (await request.get("/login")).headers()["content-security-policy"];
    expect(first).toBeTruthy();
    const scriptSrc = first.split("; ").find((d) => d.startsWith("script-src")) ?? "";
    expect(scriptSrc).toMatch(/'nonce-[A-Za-z0-9+/=]+'/);
    expect(scriptSrc).toContain("'strict-dynamic'");
    expect(scriptSrc).not.toContain("'unsafe-inline'");
    expect(scriptSrc).not.toContain("'unsafe-eval'"); // production build
    expect(first).toContain("object-src 'none'");
    expect(first).toContain("frame-ancestors 'none'");
    expect(first).toContain("base-uri 'self'");
    expect(second).not.toBe(first); // a reused nonce would be guessable
  });

  test("the app still works under the policy: no violations from login through a finished run", async ({ page }) => {
    await watchForCspViolations(page);
    await signedIn(page);
    await expect(page.getByRole("heading", { name: "Spend ceilings" })).toBeVisible(); // meters use style attributes
    await startRun(page, "How do vector databases work?");
    await expect(page.getByText("Completed", { exact: true })).toBeVisible(); // trace streamed and report rendered
    await expect(page.getByRole("progressbar", { name: "Cost" })).toBeVisible(); // meters use style attributes
    expect(await violations(page)).toEqual([]);
  });

  test("a classic XSS payload (an inline event handler) is blocked on our pages but live without the policy", async ({
    page,
    context,
  }) => {
    const payload = '<img src="x" onerror="window.__pwned = true">';
    const inject = (target: Page) => target.evaluate((html) => document.body.insertAdjacentHTML("beforeend", html), payload);
    const pwned = (target: Page) => target.evaluate(() => (window as unknown as { __pwned?: boolean }).__pwned);

    // Control: with no policy the very same payload runs, so the result below is down to our CSP.
    const control = await context.newPage();
    await control.setContent("<body></body>");
    await inject(control);
    await expect.poll(() => pwned(control)).toBe(true);

    await watchForCspViolations(page);
    await page.goto("/login");
    await inject(page);
    await expect.poll(async () => (await violations(page)).length).toBeGreaterThan(0);
    expect(await pwned(page)).toBeUndefined();
  });
});

test.describe("cross-site request protection", () => {
  const evil = { origin: "http://evil.example" };
  const cancelUnknownRun = "/api/backend/runs/00000000-0000-0000-0000-000000000000/cancel";

  test("a state-changing request from another origin is refused, a same-origin one is not", async ({ page }) => {
    await signedIn(page); // the browser now holds the session cookie, as a victim's would
    const forged = await page.request.post(cancelUnknownRun, { headers: evil });
    expect(forged.status()).toBe(403);
    const honest = await page.request.post(cancelUnknownRun); // Origin-less, like curl: allowed through to the API
    expect(honest.status()).toBe(404); // reached the API, which has no such run
  });

  test("Fetch-Metadata alone also exposes a cross-site request", async ({ page }) => {
    await signedIn(page);
    const response = await page.request.post(cancelUnknownRun, { headers: { "sec-fetch-site": "cross-site" } });
    expect(response.status()).toBe(403);
  });

  test("a forged cross-site login and logout are refused", async ({ request }) => {
    const login = await request.post("/api/session", { headers: evil, data: { token: E2E_TOKEN } });
    expect(login.status()).toBe(403);
    expect(login.headers()["set-cookie"]).toBeUndefined();
    expect((await request.delete("/api/session", { headers: evil })).status()).toBe(403);
  });
});

test.describe("failed sign-in throttle", () => {
  const login = (token: string, address: string) =>
    ({ data: { token }, headers: { "x-forwarded-for": address } }) as const;

  test("repeated wrong tokens are cut off with a clear message; someone else can still sign in", async ({
    request,
    page,
  }) => {
    const attacker = "203.0.113.50"; // the E2E API allows 5 failures a minute per client address
    for (let attempt = 0; attempt < 5; attempt++) {
      expect((await request.post("/api/session", login("wrong-guess", attacker))).status()).toBe(401);
    }
    const cutOff = await request.post("/api/session", login("wrong-guess", attacker));
    expect(cutOff.status()).toBe(429);
    expect((await cutOff.json()).detail).toContain("Too many failed sign-in attempts");
    expect(Number(cutOff.headers()["retry-after"])).toBeGreaterThan(0);

    const rightTokenSameAddress = await request.post("/api/session", login(E2E_TOKEN, attacker));
    expect(rightTokenSameAddress.status()).toBe(429); // a lockout that spared the right guess would reveal it

    const elsewhere = await request.post("/api/session", login(E2E_TOKEN, "198.51.100.77"));
    expect(elsewhere.status()).toBe(204);
    await signedIn(page); // and the normal browser flow is unaffected
  });
});
