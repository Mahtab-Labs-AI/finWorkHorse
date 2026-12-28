import { expect, test } from "@playwright/test";

import { repaint } from "./repaint";

const PAGES = [
  { name: "empty", path: "/", heading: "Overview" },
  { name: "not-found", path: "/no-such-page", heading: "Page not found" },
];

const SESSION = {
  provider: "demo", amr: ["mfa"], mfa_reported: true, csrf_token: "demo", idle_seconds: 3600, seconds_left: 43200,
};

const headers = { "X-Session-Mark": "demo" };

// There is no API here, so the tests say that someone is signed in.
test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/auth/session", (route) => route.fulfill({ headers, json: SESSION }));
});

for (const { name, path, heading } of PAGES) {
  test(name, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 2, name: heading })).toBeVisible();
    await repaint(page);
    await expect(page).toHaveScreenshot(`${name}.png`, { fullPage: true });
  });
}

test("banner", async ({ page }) => {
  const session = { ...SESSION, provider: "google", mfa_reported: false };
  await page.route("**/api/v1/auth/session", (route) => route.fulfill({ headers, json: session }));
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Hide for 30 days" })).toBeVisible();
  await repaint(page);
  await expect(page).toHaveScreenshot("banner.png", { fullPage: true });
});

test("paused", async ({ page }) => {
  await page.route("**/api/v1/auth/session", (route) => route.fulfill({ headers, json: { ...SESSION, idle_seconds: 0 } }));
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Continue" })).toBeVisible();
  await repaint(page);
  await expect(page).toHaveScreenshot("paused.png", { fullPage: true });
});

test("sign-out-failed", async ({ page }) => {
  await page.route("**/api/v1/auth/sign-out", (route) => route.fulfill({ status: 503, json: {} }));
  await page.goto("/");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByText("You may still be signed in")).toBeVisible();
  await repaint(page);
  await expect(page).toHaveScreenshot("sign-out-failed.png", { fullPage: true });
});
