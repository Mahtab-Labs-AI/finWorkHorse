import { expect, test } from "@playwright/test";

import { repaint } from "./repaint";

const PAGES = [
  { name: "empty", path: "/", heading: "Overview" },
  { name: "not-found", path: "/no-such-page", heading: "Page not found" },
];

for (const { name, path, heading } of PAGES) {
  test(name, async ({ page }) => {
    // There is no API here, so the test says that someone is signed in.
    const json = { provider: "demo", amr: ["mfa"], mfa_reported: true, csrf_token: "demo" };
    await page.route("**/api/v1/auth/session", (route) => route.fulfill({ json }));
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 2, name: heading })).toBeVisible();
    await repaint(page);
    await expect(page).toHaveScreenshot(`${name}.png`, { fullPage: true });
  });
}
