import { useEffect } from "react";

import { api } from "../api/client";
import { compareSession } from "./api";
import { heard, onOtherTab, type TabMessage } from "./otherTabs";
import { askedTooSoon, type Moment, now, sessionUsed, timeIsOver } from "./sessionClock";

export type Ending = "ended" | "paused" | "unreachable";
/** After "refused" the session has probably ended, so the figures are hidden if there is no answer. */
type Reason = "shown" | "refused";

const onAnswer = new Set<(sent: Moment, refused: boolean) => void>();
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
    const refused = response.status === 401 || (response.status === 403 && change);
    if (response.ok) sessionUsed(sent);
    if (response.ok || refused) onAnswer.forEach((tell) => { tell(sent, refused); });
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
    let owed = false; // A check got no answer. It is made up for at the next answer with data.
    let dataMeanwhile = false;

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
      dataMeanwhile = false;
      const answer = await compareSession();
      asked = undefined;
      if (over as boolean) return; // Ended meanwhile, which TypeScript doesn't see.
      owed = answer === "unreachable";
      if (owed && dataMeanwhile) next ??= "shown";
      if (answer === "ended") end("ended");
      else if (answer === "unreachable" && reason === "refused") end("unreachable");
      else if (next) void ask(next);
    };

    const onShow = () => {
      if (document.visibilityState === "visible") void ask("shown");
    };
    const hearAnswer = (sent: Moment, refused: boolean) => {
      dataMeanwhile = true;
      if (refused) void ask("refused", sent);
      else if (owed) void ask("shown");
    };
    const hearTab = (message: TabMessage) => {
      if (over) return;
      if (message === "changed") end("ended");
      else if (message === "maybe") void ask("shown");
      else for (const seconds of [2, 12]) setTimeout(() => void ask("shown"), seconds * 1000);
    };
    // Often, because one long timer would also sleep when the computer does.
    const timer = setInterval(look, 1000);
    document.addEventListener("visibilitychange", onShow);
    onAnswer.add(hearAnswer);
    const stopListening = onOtherTab(hearTab);
    // What came while the app was starting. Later, because React can't replace the app in an effect.
    queueMicrotask(() => {
      heard.forEach((at, message) => { if (askedTooSoon(at, message === "soon" ? 12 : 0)) hearTab(message); });
    });
    return () => {
      over = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onShow);
      onAnswer.delete(hearAnswer);
      stopListening();
    };
  }, [shown, onEnd]);
}
