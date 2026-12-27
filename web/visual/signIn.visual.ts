import { expect, test } from "@playwright/test";

import { repaint } from "./repaint";

const SCREENS: { name: string; path?: string; session: number; providers: string[]; shows: string }[] = [
  { name: "sign-in", session: 401, providers: ["google"], shows: "You are signed out after 1 hour" },
  {
    name: "sign-in-refused",
    path: "/sign-in?error=not_allowed",
    session: 401,
    providers: ["google"],
    shows: "This account can't sign in here",
  },
  { name: "sign-in-not-set-up", session: 401, providers: [], shows: "Sign-in isn't set up" },
  { name: "unreachable", session: 502, providers: [], shows: "finWorkHorse can't be reached" },
];

for (const { name, path = "/", session, providers, shows } of SCREENS) {
  test(name, async ({ page }) => {
    await page.route("**/api/v1/auth/session", (route) => route.fulfill({ status: session, json: {} }));
    await page.route("**/api/v1/auth/providers", (route) => route.fulfill({ json: { providers } }));
    await page.goto(path);
    await expect(page.getByText(shows)).toBeVisible();
    await repaint(page);
    await expect(page).toHaveScreenshot(`${name}.png`, { fullPage: true });
  });
}
