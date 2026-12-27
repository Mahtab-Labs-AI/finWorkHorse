import { useEffect } from "react";

import { api } from "../api/client";
import { compareSession } from "./api";
import { type Moment, now, sessionUsed, timeIsOver } from "./sessionClock";

export type Ending = "ended" | "paused" | "unreachable";
type Reason = "shown" | "refused";

const onRefusal = new Set<(sent: Moment) => void>();
const sentAt = new Map<string, Moment>();

// Every request for data goes through this client. Those for the session itself are left out.
api.use({
  onRequest({ id, schemaPath }) {
    if (!schemaPath.startsWith("/api/v1/auth/")) sentAt.set(id, now());
  },
  onResponse({ id, request, response }) {
    const sent = sentAt.get(id);
    if (!sent) return;
    sentAt.delete(id);
    const change = !["GET", "HEAD", "OPTIONS"].includes(request.method);
    if (response.ok) sessionUsed(sent);
    else if (response.status === 401 || (response.status === 403 && change)) onRefusal.forEach((tell) => { tell(sent); });
  },
  onError({ id }) {
    sentAt.delete(id);
  },
});

/**
 * While the app is shown, notices that its session may have ended, and calls `onEnd` once.
 * Asking the API keeps a session alive, so only something a person did may cause it, never the clock.
 */
export function useSessionEnd(shown: boolean, onEnd: (ending: Ending) => void) {
  useEffect(() => {
    if (!shown) return;
    let over = false;
    let asked: Moment | undefined;
    let next: Reason | undefined;

    const end = (ending: Ending) => {
      over = true;
      onEnd(ending);
    };
    const look = () => {
      if (!over && timeIsOver()) end("paused");
    };
    const ask = async (reason: Reason, since = now()) => {
      look();
      if (over) return;
      if (asked) {
        // Requests sent before the question share it. For anything newer, its answer may be too old.
        if (reason === "shown") next ??= reason;
        else if (since.steady > asked.steady) next = reason;
        return;
      }
      asked = now();
      next = undefined;
      const answer = await compareSession();
      asked = undefined;
      if (over as boolean) return; // Ended meanwhile, which TypeScript doesn't see.
      if (answer === "ended") end("ended");
      else if (answer === "unreachable" && reason === "refused") end("unreachable");
      else if (next) void ask(next);
    };

    const onShow = () => {
      if (document.visibilityState === "visible") void ask("shown");
    };
    const onRefused = (sent: Moment) => void ask("refused", sent);
    // Often, because one long timer would also sleep when the computer does.
    const timer = setInterval(look, 1000);
    document.addEventListener("visibilitychange", onShow);
    onRefusal.add(onRefused);
    return () => {
      over = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onShow);
      onRefusal.delete(onRefused);
    };
  }, [shown, onEnd]);
}
