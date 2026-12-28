import { api, isPageMark, MARK_HEADER, setCsrfToken, setPageMark } from "../api/client";
import { markSignOut, tellOtherTabs } from "./otherTabs";
import { now, startClock } from "./sessionClock";

export type SessionStatus = "signed-in" | "signed-out" | "unreachable";

const TIMEOUT_MS = 10_000;

let withoutSecondStep: string | undefined;
/** The provider of this session, if it didn't report a second step. */
export const providerWithoutSecondStep = () => withoutSecondStep;

/** A server that accepts a request and never answers is an outage too. */
const inTime = <T,>(answer: Promise<T>) =>
  Promise.race([answer, new Promise<never>((_, reject) => setTimeout(reject, TIMEOUT_MS))]);

/** An outage is never "signed out". Asking starts the session's hour again in the API. */
async function askSession() {
  const sent = now();
  try {
    const { data, response } = await inTime(api.GET("/api/v1/auth/session"));
    if (response.status === 401) return "signed-out";
    if (typeof data?.csrf_token !== "string") return "unreachable";
    if (!Number.isFinite(data.idle_seconds) || !Number.isFinite(data.seconds_left)) return "unreachable";
    const mark = response.headers.get(MARK_HEADER);
    if (!mark) return "unreachable"; // An older API: the page could trust none of its answers.
    return { ...data, mark, sent };
  } catch {
    return "unreachable"; // No connection, no answer, or a web page in place of JSON.
  }
}

/** Asks who this browser is signed in as, and keeps its CSRF token and its time limits. */
export async function checkSession(): Promise<SessionStatus> {
  const found = await askSession();
  if (typeof found === "string") return found;
  setPageMark(found.mark);
  // With another session's token, this page could change that person's data.
  if (isPageMark(found.mark)) setCsrfToken(found.csrf_token);
  withoutSecondStep = found.mfa_reported ? undefined : found.provider;
  startClock(found.sent, found.idle_seconds, found.seconds_left);
  return "signed-in";
}

/** Whether the session that this page started with is still there. Tabs share the cookie, not the page. */
export async function compareSession(): Promise<"same" | "ended" | "unreachable"> {
  const found = await askSession();
  if (found === "unreachable") return found;
  if (found === "signed-out" || !isPageMark(found.mark)) return "ended";
  startClock(found.sent, found.idle_seconds, found.seconds_left);
  return "same";
}

const isSignedOut = (status: number) => status === 204 || status === 401; // 401: it had already ended.

/** Tells the other tabs by itself, because the answer may come after we stopped waiting, or never. */
async function postSignOut(token?: string) {
  const onClose = () => {
    tellOtherTabs("soon");
  };
  window.addEventListener("pagehide", onClose);
  markSignOut();
  try {
    // keepalive: the browser finishes it even if the person closes the tab at once.
    const { response } = await api.POST("/api/v1/auth/sign-out", {
      keepalive: true,
      headers: token ? { "X-CSRF-Token": token } : {},
    });
    if (isSignedOut(response.status)) tellOtherTabs("changed");
    return response.status;
  } finally {
    window.removeEventListener("pagehide", onClose);
  }
}

/** Ends the session. False when the API didn't confirm it: the person may still be signed in. */
export async function signOut(): Promise<boolean> {
  try {
    let status = await inTime(postSignOut());
    if (status === 403) {
      // Another tab signed in since, so the token is out of date. Once only, never in a loop.
      // A 401 here confirms nothing: the API has the session, but refuses it since its settings changed.
      const found = await askSession();
      if (typeof found === "string") return false;
      status = await inTime(postSignOut(found.csrf_token));
    }
    return isSignedOut(status);
  } catch {
    return false;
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
