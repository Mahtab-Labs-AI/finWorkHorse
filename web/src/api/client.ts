import createClient, { type ClientOptions } from "openapi-fetch";
// Written from openapi.json by `pnpm generate` and not committed.
import type { paths } from "./schema";

/** The generated paths already start with /api/v1, so the base is only the page's origin. */
export function createApiClient(options: ClientOptions = {}) {
  return createClient<paths>({ baseUrl: window.location.origin, ...options });
}

/** Money, prices and ratios arrive as text: never turn them into a number to calculate (ADR-0010). */
export const api = createApiClient();
