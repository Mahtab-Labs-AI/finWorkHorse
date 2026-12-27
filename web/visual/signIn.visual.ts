import { expect, test } from "@playwright/test";

import { repaint } from "./repaint";

const SCREENS = [
  { name: "sign-in", session: 401, providers: ["google"], shows: "You are signed out after 1 hour" },
  { name: "sign-in-not-set-up", session: 401, providers: [], shows: "Sign-in isn't set up" },
  { name: "unreachable", session: 502, providers: [], shows: "finWorkHorse can't be reached" },
];

for (const { name, session, providers, shows } of SCREENS) {
  test(name, async ({ page }) => {
    await page.route("**/api/v1/auth/session", (route) => route.fulfill({ status: session, json: {} }));
    await page.route("**/api/v1/auth/providers", (route) => route.fulfill({ json: { providers } }));
    await page.goto("/");
    await expect(page.getByText(shows)).toBeVisible();
    await repaint(page);
    await expect(page).toHaveScreenshot(`${name}.png`, { fullPage: true });
  });
}
