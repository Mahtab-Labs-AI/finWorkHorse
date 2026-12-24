import { describe, expect, expectTypeOf, it } from "vitest";
import { createApiClient } from "./client";

function clientReturning(status: number, body: unknown) {
  const sent: string[] = [];
  const client = createApiClient({
    fetch: (request) => {
      sent.push(request.url);
      return Promise.resolve(Response.json(body, { status }));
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
});
