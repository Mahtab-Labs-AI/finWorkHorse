import { markRestart } from "./otherTabs";

/** Starts the app again, at another address if given. Only this empties the page's memory for sure. */
export function reload(address?: string) {
  markRestart(address);
  window.location.reload();
}
