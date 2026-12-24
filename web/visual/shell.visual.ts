import { expect, test } from "@playwright/test";

const PAGES = [
  { name: "empty", path: "/", heading: "Overview" },
  { name: "not-found", path: "/no-such-page", heading: "Page not found" },
];

for (const { name, path, heading } of PAGES) {
  test(name, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 2, name: heading })).toBeVisible();
    await expect(page).toHaveScreenshot(`${name}.png`, { fullPage: true });
  });
}
