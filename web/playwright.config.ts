import { defineConfig } from "@playwright/test";

const SIZES = { desktop: { width: 1280, height: 800 }, phone: { width: 375, height: 812 } };
const THEMES = ["light", "dark"] as const;

// Run through `make test-visual`, never directly: other browsers and fonts give different images.
export default defineConfig({
  testDir: "visual",
  testMatch: "*.visual.ts",
  outputDir: "visual/results",
  snapshotPathTemplate: "visual/screens/{arg}-{projectName}{ext}",
  // A missing reference image fails; only `make update-visual` writes them.
  updateSnapshots: "none",
  forbidOnly: true,
  reporter: "list",
  // The default threshold (0.2) misses small colour changes. One browser build needs no slack.
  expect: { toHaveScreenshot: { threshold: 0, maxDiffPixels: 0 } },
  use: { baseURL: "http://127.0.0.1:4173" },
  webServer: {
    command: "node_modules/.bin/vite preview --configLoader runner --host 127.0.0.1 --port 4173 --strictPort",
    url: "http://127.0.0.1:4173",
  },
  projects: Object.entries(SIZES).flatMap(([size, viewport]) =>
    THEMES.map((colorScheme) => ({ name: `${size}-${colorScheme}`, use: { viewport, colorScheme } })),
  ),
});
