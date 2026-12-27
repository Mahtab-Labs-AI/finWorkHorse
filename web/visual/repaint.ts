/// <reference lib="dom" />
import type { Page } from "@playwright/test";

/** Paints the whole page again. A panel drawn over a loading state differs by a few corner pixels. */
export async function repaint(page: Page) {
  await page.evaluate(async () => {
    document.body.style.display = "none";
    for (let frame = 0; frame < 2; frame += 1) await new Promise(requestAnimationFrame);
    document.body.style.display = "";
  });
}
