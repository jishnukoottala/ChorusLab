import { expect, test, type Page } from "@playwright/test";
import { cspViolations, signedIn, startRun, watchForCspViolations } from "./helpers";

/**
 * T-18: the report is Markdown built from text that came from untrusted web pages. Our backend escapes it, but the
 * browser must stay safe even if that layer were ever bypassed, so these tests feed the renderer a hostile report
 * directly (by rewriting the run-detail response) and check what the page does with it.
 */
const EVIL_HOST = "https://evil.example";

const HOSTILE_REPORT = `# Hostile report

A normal sentence with [a safe link](https://example.com/page) and **bold text**.

[js link](javascript:window.__pwned=true)

[data link](data:text/html,<script>window.__pwned=true</script>)

[vbscript link](vbscript:msgbox(1))

<script>window.__pwned = true</script>

<img src="x" onerror="window.__pwned = true">

<iframe src="${EVIL_HOST}/frame"></iframe>

<a href="javascript:window.__pwned=true">raw html link</a>

<div style="position:fixed;inset:0">overlay</div>

![tracking pixel](${EVIL_HOST}/pixel.png)

[phishing](${EVIL_HOST}/login)
`;

async function openReportWith(page: Page, markdown: string) {
  await startRun(page, "How do vector databases work?");
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();
  await page.route(/\/api\/backend\/runs\/[0-9a-f-]+$/, async (route) => {
    const body = await (await route.fetch()).json();
    await route.fulfill({ contentType: "application/json", body: JSON.stringify({ ...body, report_markdown: markdown }) });
  });
  await page.reload();
  await expect(page.getByRole("region", { name: "Report", exact: true })).toBeVisible();
}

test.describe("a hostile report", () => {
  test("is shown as inert text: no script, frame or handler elements, and nothing runs", async ({ page }) => {
    await watchForCspViolations(page);
    await signedIn(page);
    await openReportWith(page, HOSTILE_REPORT);
    const report = page.getByRole("region", { name: "Report", exact: true });

    for (const dangerous of ["script", "iframe", "style", "object", "embed", "form", "[onerror]", "[onclick]", "[style]"]) {
      expect(await report.locator(dangerous).count(), `<${dangerous}> must not be rendered`).toBe(0);
    }
    await expect(report.getByText("Hostile report")).toBeVisible(); // it still renders, it is not blanked
    await expect(report.locator("strong")).toHaveText("bold text");

    await page.waitForTimeout(500); // give a payload every chance to fire
    expect(await page.evaluate(() => (window as unknown as { __pwned?: boolean }).__pwned)).toBeUndefined();
  });

  test("keeps only safe link targets: unsafe links become plain text, safe ones open without leaking the opener", async ({
    page,
  }) => {
    await signedIn(page);
    await openReportWith(page, HOSTILE_REPORT);
    const report = page.getByRole("region", { name: "Report", exact: true });
    const links = report.locator("article a");

    // Every remaining link goes to http(s). (Not even an empty href: that would reload our own page.)
    const hrefs = await links.evaluateAll((anchors) => anchors.map((a) => a.getAttribute("href")));
    expect(hrefs.length).toBeGreaterThan(0);
    for (const href of hrefs) expect(href, `unsafe href survived: ${href}`).toMatch(/^https?:\/\//i);
    await expect(links.filter({ hasText: "a safe link" })).toHaveAttribute("href", "https://example.com/page");
    for (const anchor of await links.all()) {
      await expect(anchor).toHaveAttribute("target", "_blank");
      await expect(anchor).toHaveAttribute("rel", /noopener noreferrer/);
    }

    // The javascript:, data: and vbscript: links keep their words but are not links, so there is nothing to click.
    for (const label of ["js link", "data link", "vbscript link"]) {
      await expect(report.getByText(label)).toBeVisible();
      await expect(links.filter({ hasText: label })).toHaveCount(0);
    }
    expect(await page.evaluate(() => (window as unknown as { __pwned?: boolean }).__pwned)).toBeUndefined();
  });

  test("cannot make the browser contact another site by itself (no tracking pixel, no frame)", async ({ page }) => {
    const contacted: string[] = [];
    await page.route(`${EVIL_HOST}/**`, (route) => {
      contacted.push(route.request().url());
      return route.abort();
    });
    await watchForCspViolations(page);
    await signedIn(page);
    await openReportWith(page, HOSTILE_REPORT);
    await page.waitForTimeout(500);

    expect(contacted, "the page loaded something from the attacker's host without a click").toEqual([]);
    // The CSP is the backstop for the image: it is either not rendered or blocked, never fetched.
    const blocked = (await cspViolations(page)).filter((v) => v.includes("evil.example"));
    const imageRendered = await page.locator("article img").count();
    expect(imageRendered === 0 || blocked.length > 0).toBe(true);
  });
});
