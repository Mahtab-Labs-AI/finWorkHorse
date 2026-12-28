import { describe, expect, expectTypeOf, it } from "vitest";
import { createApiClient, setCsrfToken, setPageMark } from "./client";

setPageMark("mark-1");
const headers = { "X-Session-Mark": "mark-1" };

function clientReturning(status: number, body: unknown) {
  const sent: string[] = [];
  const client = createApiClient({
    fetch: (request) => {
      sent.push(request.url);
      return Promise.resolve(Response.json(body, { status, headers }));
    },
  });
  return { client, sent };
}

describe("API client", () => {
  it("calls the API on the page's own origin and repeats `accounts` for each account", async () => {
    const { client, sent } = clientReturning(200, {});
    await client.GET("/api/v1/lots", { params: { query: { accounts: ["a", "b"], limit: 50 } } });
    expect(sent).toEqual([`${window.location.origin}/api/v1/lots?accounts=a&accounts=b&limit=50`]);
  });

  it("returns money exactly as sent, typed as text and never as a number", async () => {
    const { client } = clientReturning(200, { market_value: "12345678901234.123456" });
    const { data } = await client.GET("/api/v1/performance/summary");
    expect(data?.market_value).toBe("12345678901234.123456");
    expectTypeOf(data?.market_value).toEqualTypeOf<string | null | undefined>();
  });

  it("returns a refused filter as an error, not as data", async () => {
    const detail = [{ loc: ["query", "from"], msg: "from must not be later than to", type: "value_error" }];
    const { client } = clientReturning(422, { detail });
    const { data, error, response } = await client.GET("/api/v1/transactions");
    expect(data).toBeUndefined();
    expect(error).toEqual({ detail });
    expect(response.status).toBe(422);
  });

  it("sends the CSRF token with every request that changes data, and with no other", async () => {
    const sent: Record<string, string | null> = {};
    const client = createApiClient({
      fetch: (request) => {
        sent[request.method] = request.headers.get("X-CSRF-Token");
        return Promise.resolve(Response.json({}));
      },
    }) as unknown as Record<string, (path: string) => Promise<unknown>>;
    setCsrfToken("csrf-1");
    for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE"]) await client[method]?.("/api/v1/x");
    expect(sent).toEqual({ GET: null, POST: "csrf-1", PUT: "csrf-1", PATCH: "csrf-1", DELETE: "csrf-1" });
  });

  // The Vite proxy answers like this when the API is down. An empty error would pass `if (error)`.
  it.each<[string, Record<string, string>]>([
    ["no Content-Length", {}],
    ["Content-Length: 0", { "Content-Length": "0" }],
  ])("returns a failure with an empty body as an error (%s)", async (_, length) => {
    const client = createApiClient({
      fetch: () => Promise.resolve(new Response("", { status: 502, headers: { ...headers, ...length } })),
    });
    const { data, error, response } = await client.GET("/api/v1/performance/summary");
    expect(data).toBeUndefined();
    expect(error).toEqual({ detail: "The API gave no reason (status 502)" });
    expect(response.status).toBe(502);
  });
});
