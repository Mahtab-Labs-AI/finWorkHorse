import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

const eslint = new ESLint();
/** Whether our lint rules find a way around the client in this code. */
async function refused(code: string, filePath = "src/layout/Page.tsx") {
  const [result] = await eslint.lintText(code, { filePath });
  return result?.messages.some(({ message }) => message.includes("web/src/api/client.ts")) ?? false;
}

// Only the client compares an answer's session with the page's (#277).
describe("Requests that go around the API client", () => {
  it.each([
    'void fetch("/api/v1/lots");',
    'void window.fetch("/api/v1/lots");',
    'void globalThis.fetch("/api/v1/lots");',
    'void globalThis["fetch"]("/api/v1/lots");',
    "const { fetch: get } = window; void get;",
    'void api.GET("/api/v1/lots", { fetch: mine });',
    "new XMLHttpRequest();",
    "new window.XMLHttpRequest();",
    'new EventSource("/api/v1/x");',
    'new WebSocket("/api/v1/x");',
    'navigator.sendBeacon("/api/v1/x");',
    'import createClient from "openapi-fetch"; void createClient;',
    'export { default } from "openapi-fetch";',
    'void import("openapi-fetch");',
  ])("are refused by the linter: %s", async (code) => {
    expect(await refused(code)).toBe(true);
  });

  it("are allowed only in the client and in tests", async () => {
    const code = 'void fetch("/x");';
    const files = ["src/api/client.ts", "src/test/fakeApi.ts", "src/auth/a.test.tsx", "visual/a.visual.ts"];
    for (const file of files) expect(await refused(code, file), file).toBe(false);
    for (const file of ["src/auth/api.ts", "src/api/other.ts", "src/main.tsx"]) expect(await refused(code, file), file).toBe(true);
    expect(await refused('import { api } from "../api/client"; void api.GET("/api/v1/lots");')).toBe(false);
  });
});
