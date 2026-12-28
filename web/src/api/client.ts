import createClient, { type ClientOptions, type Middleware } from "openapi-fetch";
// Written from openapi.json by `pnpm generate` and not committed.
import type { paths } from "./schema";

export const MARK_HEADER = "X-Session-Mark";

let pageMark: string | undefined;

/** Names the session that this page started with. The first one stays: another session needs a new page. */
export function setPageMark(mark: string) {
  pageMark ??= mark;
}

export const isPageMark = (mark: string) => mark === pageMark;

const refusals = new WeakMap<Response, "another" | "unmarked">();
/** Why the page got our own error in place of an answer: it named another session, or none. */
export const refusalOf = (response: Response) => refusals.get(response);

/**
 * All tabs share the cookie, so an answer can be for someone who signed in since (#277). Compared
 * before anything reads it. Those under /auth/ hold no portfolio data: src/auth/api.ts checks them.
 */
async function onlyForThisPage(request: Request, answer: Promise<Response>) {
  const response = await answer;
  if (new URL(request.url).pathname.startsWith("/api/v1/auth/")) return response;
  const mark = response.headers.get(MARK_HEADER);
  if (mark && isPageMark(mark)) return response;
  void response.body?.cancel().catch(() => undefined);
  // A new answer, so nothing of the refused one is left in it. Only a 401 keeps its meaning.
  const refusal = Response.json(
    { detail: mark ? "This answer was for another session" : "This answer didn't come from the API" },
    { status: !mark && response.status === 401 ? 401 : 502 },
  );
  refusals.set(refusal, mark ? "another" : "unmarked");
  return refusal;
}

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

/** The API refuses a request that changes data without the session's token. */
const sendCsrfToken: Middleware = {
  onRequest({ request }) {
    const change = !["GET", "HEAD", "OPTIONS"].includes(request.method);
    if (change && !request.headers.has("X-CSRF-Token")) request.headers.set("X-CSRF-Token", csrfToken);
    return request;
  },
};

/** The generated paths already start with /api/v1, so the base is only the page's origin. */
export function createApiClient(options: ClientOptions = {}) {
  const send = options.fetch ?? fetch;
  const client = createClient<paths>({
    baseUrl: window.location.origin,
    ...options,
    fetch: (request) => onlyForThisPage(request, send(request)),
  });
  client.use(emptyFailures, sendCsrfToken);
  return client;
}

/** Money, prices and ratios arrive as text: never turn them into a number to calculate (ADR-0010). */
export const api = createApiClient();
