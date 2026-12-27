import createClient, { type ClientOptions, type Middleware } from "openapi-fetch";
// Written from openapi.json by `pnpm generate` and not committed.
import type { paths } from "./schema";

/** openapi-fetch gives an empty error body as "" or undefined, which `if (error)` would miss. */
const emptyFailures: Middleware = {
  async onResponse({ response }) {
    if (response.ok || (await response.clone().text()) !== "") return undefined;
    const { status, statusText } = response;
    return Response.json({ detail: `The API gave no reason (status ${status})` }, { status, statusText });
  },
};

// Only in this variable: never in storage, an address or a log.
let csrfToken = "";

export function setCsrfToken(token: string) {
  csrfToken = token;
}

export const isCsrfToken = (token: string) => token === csrfToken;

/** The API refuses a request that changes data without the session's token. */
const sendCsrfToken: Middleware = {
  onRequest({ request }) {
    if (!["GET", "HEAD", "OPTIONS"].includes(request.method)) request.headers.set("X-CSRF-Token", csrfToken);
    return request;
  },
};

/** The generated paths already start with /api/v1, so the base is only the page's origin. */
export function createApiClient(options: ClientOptions = {}) {
  const client = createClient<paths>({ baseUrl: window.location.origin, ...options });
  client.use(emptyFailures, sendCsrfToken);
  return client;
}

/** Money, prices and ratios arrive as text: never turn them into a number to calculate (ADR-0010). */
export const api = createApiClient();
