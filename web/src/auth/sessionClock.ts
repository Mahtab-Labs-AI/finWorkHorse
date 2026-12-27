export type Moment = { wall: number; steady: number };

export const now = (): Moment => ({ wall: Date.now(), steady: performance.now() });

/** The larger of two clocks: `steady` can stop while the computer sleeps, and `wall` can be set back. */
const secondsSince = (then: Moment) =>
  Math.max(Date.now() - then.wall, performance.now() - then.steady) / 1000;

let limits = { idle: Infinity, left: Infinity };
let checked = now();
let used = checked;

/** Both limits come from the API. `sent` is when it was asked, so the page never counts too long. */
export function startClock(sent: Moment, idleSeconds: number, secondsLeft: number) {
  limits = { idle: idleSeconds, left: secondsLeft };
  checked = sent;
  sessionUsed(sent);
}

/** Whether the API was asked less than this long after a moment, so that its answer may be too old. */
export const askedTooSoon = (after: Moment, seconds: number) => checked.steady <= after.steady + seconds * 1000;

/** A request that succeeded, by when it was sent. Answers can arrive in another order. */
export function sessionUsed(sent: Moment) {
  if (sent.steady > used.steady) used = sent;
}

export const timeIsOver = () => secondsSince(used) >= limits.idle || secondsSince(checked) >= limits.left;
