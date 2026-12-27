import { api } from "../api/client";

export type SessionStatus = "signed-in" | "signed-out" | "unreachable";

const TIMEOUT_MS = 10_000;

/** A server that accepts a request and never answers is an outage too. */
const inTime = <T,>(answer: Promise<T>) =>
  Promise.race([answer, new Promise<never>((_, reject) => setTimeout(reject, TIMEOUT_MS))]);

/** Asks who this browser is signed in as. An outage is never "signed out". */
export async function checkSession(): Promise<SessionStatus> {
  try {
    const { data, response } = await inTime(api.GET("/api/v1/auth/session"));
    if (response.status === 401) return "signed-out";
    return typeof data?.csrf_token === "string" ? "signed-in" : "unreachable";
  } catch {
    return "unreachable"; // No connection, no answer, or a web page in place of JSON.
  }
}

/** The names of the sign-in providers, or null when they can't be loaded. */
export async function loadProviders(): Promise<string[] | null> {
  try {
    const { data } = await inTime(api.GET("/api/v1/auth/providers"));
    return Array.isArray(data?.providers) ? data.providers : null;
  } catch {
    return null;
  }
}
