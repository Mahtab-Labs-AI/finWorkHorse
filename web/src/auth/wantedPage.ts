import { AREAS } from "../layout/areas";
import { DATE_RANGES, toRangeSearch } from "../layout/dateRange";

const KEY = "wanted-page";

const addressOf = (path: string, range: unknown) => {
  const shown = toRangeSearch(range).range;
  return shown ? `${path}?range=${shown}` : path;
};

/** Every address that may be saved or opened. Comparing whole addresses leaves no way to another site. */
const ADDRESSES = AREAS.flatMap(({ path }) => DATE_RANGES.map(({ value }) => addressOf(path, value)));

/** Keeps the page and date range for after the sign-in, in this tab only. */
export function saveWantedPage() {
  const path = window.location.pathname.replace(/\/+$/, "") || "/";
  if (path === "/sign-in") return; // A second try: keep the page from the first.
  const ranges = new URLSearchParams(window.location.search).getAll("range");
  const address = addressOf(path, ranges.length === 1 ? ranges[0] : undefined);
  try {
    if (ADDRESSES.includes(address)) sessionStorage.setItem(KEY, address);
    else sessionStorage.removeItem(KEY);
  } catch {
    // Storage is blocked: signing in opens Overview.
  }
}

/** The saved page, only once. Undefined when there is none, or when it isn't one of ours. */
export function takeWantedPage() {
  try {
    const saved = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    return ADDRESSES.find((address) => address === saved);
  } catch {
    return undefined;
  }
}
