import { type Moment, now } from "./sessionClock";

/**
 * All that the tabs tell each other.
 * "changed": someone signed out, so the others end. "maybe": they ask who is signed in.
 * "soon": a sign-out may still go through, so they ask when the API has had time to finish it.
 */
export type TabMessage = "changed" | "maybe" | "soon";

const channel = open();
/** When this tab last heard each message, also while it was still starting. */
export const heard = new Map<TabMessage, Moment>();
onOtherTab((message) => heard.set(message, now()));

function open() {
  try {
    return new BroadcastChannel("finworkhorse-session");
  } catch {
    return undefined; // Missing or blocked: the other tabs find out when they are shown.
  }
}

const RESTARTED = "restarted";
const SIGNING_OUT = "signing-out";
const startedAs: unknown = window.history.state;
const restarted = startedAs === RESTARTED || startedAs === SIGNING_OUT;
if (restarted) window.history.replaceState(null, "");
// This tab's own sign-out wasn't confirmed before the page was left, so it checks later as well.
if (startedAs === SIGNING_OUT) heard.set("soon", now());

/** Before the request, because a browser keeps no change to the entry once the page is closing. */
export function markSignOut() {
  window.history.replaceState(SIGNING_OUT, "");
}

/** Notes in the history entry that the app restarts itself, which may be because of a message. */
export function markRestart(address?: string) {
  const unclear = !address && window.history.state === SIGNING_OUT;
  window.history.replaceState(unclear ? SIGNING_OUT : RESTARTED, "", address);
}

/** A sign-in ends with a start of the app, perhaps in a new tab. Its own restarts tell nobody. */
export function tellAboutStart() {
  if (!restarted) tellOtherTabs("maybe");
}

/** Never because of a message, or because of a restart that one caused: tabs must not answer each other. */
export function tellOtherTabs(message: TabMessage) {
  channel?.postMessage(message);
}

export function onOtherTab(listener: (message: TabMessage) => void) {
  const hear = ({ data }: MessageEvent<TabMessage>) => {
    listener(data);
  };
  channel?.addEventListener("message", hear);
  return () => channel?.removeEventListener("message", hear);
}
