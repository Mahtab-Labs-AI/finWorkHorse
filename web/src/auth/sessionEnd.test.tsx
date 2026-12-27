import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useContext } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  type Answer, fakeApi, MARK, SESSION, SESSION_INFO, SIGN_OUT, signedOut, silence,
} from "../test/fakeApi";

const reload = vi.hoisted(() => vi.fn());
vi.mock("./reload", () => ({ reload }));

const LOTS = "/api/v1/lots";
const FIGURE = "123,456.78";
const ok: Answer = () => Response.json({});
const fails = (status: number): Answer => () => new Response("", { status });
// Other numbers than the real ones: the clock must use what the API says.
const session = (mark = "mark-1"): Answer => () =>
  Response.json({ ...SESSION_INFO, csrf_token: `token of ${mark}`, idle_seconds: 100, seconds_left: 1000 }, { headers: { [MARK]: mark } });

/** The browser's channel between tabs. As there, a channel doesn't hear its own messages. */
class Channel extends EventTarget {
  static open = new Set<Channel>();
  static sent: unknown[] = [];
  constructor(readonly name: string) {
    super();
    Channel.open.add(this);
  }
  postMessage(data: unknown) {
    Channel.sent.push(data);
    for (const other of Channel.open) {
      if (other !== this && other.name === this.name) other.dispatchEvent(new MessageEvent("message", { data }));
    }
  }
}
function fromAnotherTab(message: "changed" | "maybe" | "soon") {
  const [ours] = Channel.open;
  if (ours) new Channel(ours.name).postMessage(message);
  Channel.sent = [];
}

// `wall` is the system's clock. `steady` can't be set, but stops on some computers while they sleep.
const passed = { wall: 0, steady: 0 };
function pass(wall: number, steady = wall) {
  passed.wall += wall * 1000;
  passed.steady += steady * 1000;
}
const tick = () => vi.advanceTimersByTime(1000);
const showTab = () => document.dispatchEvent(new Event("visibilitychange"));

/** The app with a made-up figure, as a browser starts it. Returns the paths asked for, and the client. */
async function open(answers: Record<string, Answer> = {}, address = "/risk", shows = /Total/, state: unknown = null) {
  cleanup();
  Channel.open.clear();
  Channel.sent = [];
  window.history.replaceState(state, "", address);
  vi.resetModules();
  const answering: Record<string, Answer> = { [SESSION]: session(), [LOTS]: ok, ...answers };
  const asked = fakeApi(answering);
  const { SessionGate } = await import("./SessionGate");
  const { SignOutContext } = await import("./signOutContext");
  const { api } = await import("../api/client");
  const SignOut = () => <button onClick={useContext(SignOutContext)}>Sign out</button>;
  render(<SessionGate><p>Total ${FIGURE}</p><SignOut /></SessionGate>);
  await screen.findByText(shows);
  await settle(); // React starts the clock just after the figure is on the page.
  asked.length = 0;
  const told = Channel.sent; // while it started
  Channel.sent = [];
  return { asked, answering, api, told };
}

/** Holds the next answer back until it is given. */
function hold(answering: Record<string, Answer>, path: string) {
  let give: (response: Response) => void = () => undefined;
  answering[path] = () => new Promise((resolve) => (give = resolve));
  return (response: Response) => { give(response); };
}

const isShown = () => document.documentElement.outerHTML.includes(FIGURE);
/** Lets every answer that is on its way arrive, also while a test holds the timers. */
const realTimeout = setTimeout;
const settle = () => new Promise((resolve) => realTimeout(resolve, 20));

beforeEach(() => {
  reload.mockReset();
  sessionStorage.clear();
  Object.assign(passed, { wall: 0, steady: 0 });
  const [date, steady] = [Date.now.bind(Date), performance.now.bind(performance)];
  vi.spyOn(Date, "now").mockImplementation(() => date() + passed.wall);
  vi.spyOn(performance, "now").mockImplementation(() => steady() + passed.steady);
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  vi.stubGlobal("BroadcastChannel", Channel);
  Channel.sent = [];
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("when the time is over", () => {
  it.each([
    ["in an open tab", 101, 101],
    ["while the computer slept", 101, 0],
    ["although the system clock was set back", -5000, 101],
    ["or may be, because the system clock was set forward", 5000, 0],
  ])("hides everything and asks nothing until Continue: %s", async (_, wall, steady) => {
    const { asked, api } = await open();
    pass(90);
    tick();
    expect(isShown()).toBe(true);
    pass(wall, steady);
    tick();
    expect(isShown()).toBe(false);
    expect(screen.getByRole("main")).toHaveFocus();
    expect(screen.getByRole("main")).toHaveTextContent("because your session may have ended");

    tick();
    showTab();
    fromAnotherTab("changed");
    await settle();
    expect(asked).toEqual([]);
    await api.GET("/api/v1/lots"); // an answer that arrives now changes nothing
    expect(isShown()).toBe(false);
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(reload).toHaveBeenCalledExactlyOnceWith();
  });

  it("starts the hour again with each successful request, from when it was sent", async () => {
    const { answering, api } = await open();
    pass(90);
    await api.GET("/api/v1/lots");
    pass(90);
    tick();
    expect(isShown()).toBe(true);

    const answer = hold(answering, LOTS);
    const slow = api.GET("/api/v1/lots");
    await settle();
    pass(5);
    answer(await ok());
    await slow;
    pass(96);
    tick();
    expect(isShown()).toBe(false);
  });

  it("doesn't start the hour again with a failed request", async () => {
    const { api } = await open({ [LOTS]: fails(500) });
    pass(90);
    await api.GET("/api/v1/lots");
    pass(11);
    tick();
    expect(isShown()).toBe(false);
  });

  it("hides everything at the end of the 12 hours, also in use", async () => {
    const { api } = await open();
    for (let i = 0; i < 11; i++) {
      pass(90);
      await api.GET("/api/v1/lots");
      tick();
      expect(isShown()).toBe(true);
    }
    pass(11);
    tick();
    expect(isShown()).toBe(false);
  });

  it("hides everything before a tab that was slowed down is painted, also without the API", async () => {
    const { asked } = await open({ [SESSION]: session() });
    fakeApi({});
    pass(101);
    showTab(); // no tick, and nothing awaited
    expect(isShown()).toBe(false);
    expect(asked).toEqual([]);
  });
});

describe("asking again who is signed in", () => {
  const others: [string, Answer, "stays" | "ends"][] = [
    ["the same session", session(), "stays"],
    ["nobody", signedOut, "ends"],
    ["another session", session("mark-2"), "ends"],
  ];

  it.each([...others, ["no answer", fails(503), "stays"] as const])(
    "when the tab is shown: %s",
    async (_, answer, result) => {
      const { asked, answering } = await open();
      answering[SESSION] = answer;
      showTab();
      await settle();
      expect(asked).toEqual([SESSION]);
      expect(isShown()).toBe(result === "stays");
      expect(reload.mock.calls).toEqual(result === "ends" ? [[]] : []);
    },
  );

  it.each(others)("once for requests that are refused together: %s", async (_, answer, result) => {
    const { asked, answering, api } = await open({ [LOTS]: signedOut });
    answering[SESSION] = answer;
    await Promise.all([1, 2, 3].map(() => api.GET("/api/v1/lots")));
    await settle();
    expect(asked).toEqual([LOTS, LOTS, LOTS, SESSION]);
    expect(isShown()).toBe(result === "stays");
    expect(reload.mock.calls).toEqual(result === "ends" ? [[]] : []);
  });

  it.each(["a refused request", "showing the tab", "a message"])("asks once more after %s during a check", async (event) => {
    const { asked, answering, api } = await open({ [LOTS]: signedOut });
    const answer = hold(answering, SESSION);
    showTab();
    await settle();
    answering[SESSION] = signedOut;
    if (event === "showing the tab") showTab();
    else if (event === "a message") fromAnotherTab("maybe");
    else await api.GET("/api/v1/lots");
    answer(await session()()); // which was true before the event
    await settle();
    expect(asked.filter((path) => path === SESSION)).toHaveLength(2);
    expect(isShown()).toBe(false);
  });

  it("asks once more after a message in the same moment as a check, because browsers round the time", async () => {
    const { answering } = await open();
    vi.spyOn(performance, "now").mockReturnValue(performance.now());
    const answer = hold(answering, SESSION);
    showTab();
    await settle();
    answering[SESSION] = signedOut;
    fromAnotherTab("maybe");
    answer(await session()());
    await settle();
    expect(isShown()).toBe(false);
  });

  it("stays without an answer when the tab was shown during a check", async () => {
    const { answering, api } = await open({ [LOTS]: signedOut });
    const answer = hold(answering, SESSION);
    await api.GET("/api/v1/lots");
    await settle();
    answering[SESSION] = fails(503);
    showTab();
    answer(await session()());
    await settle();
    expect(isShown()).toBe(true);
  });

  it.each(others)("when someone may have signed in or out in another tab: %s", async (_, answer, result) => {
    const { asked, answering } = await open();
    answering[SESSION] = answer;
    fromAnotherTab("maybe");
    await settle();
    expect(asked).toEqual([SESSION]);
    expect(isShown()).toBe(result === "stays");
    expect(reload.mock.calls).toEqual(result === "ends" ? [[]] : []);
    expect(Channel.sent).toEqual([]); // never an answer to a message
  });

  it("ends at once, without asking, when someone signed in or out in another tab", async () => {
    const { asked } = await open();
    showTab(); // a check on its way doesn't hold it up
    fromAnotherTab("changed");
    expect(isShown()).toBe(false);
    expect(reload).toHaveBeenCalledExactlyOnceWith();
    await settle();
    expect(asked).toEqual([SESSION]);
    expect(Channel.sent).toEqual([]);
  });

  it("catches up on a check without an answer at the next answer with data", async () => {
    const { asked, answering, api } = await open();
    answering[SESSION] = fails(503);
    fromAnotherTab("maybe");
    await settle();
    expect(isShown()).toBe(true);
    answering[SESSION] = session("mark-2");
    await api.GET("/api/v1/lots");
    await settle();
    expect(asked).toEqual([SESSION, LOTS, SESSION]);
    expect(isShown()).toBe(false);
  });

  it("asks again if data arrived during a check that got no answer", async () => {
    const { asked, answering, api } = await open();
    const answer = hold(answering, SESSION);
    fromAnotherTab("maybe");
    await settle();
    await api.GET("/api/v1/lots"); // perhaps already another person's
    answering[SESSION] = session("mark-2");
    answer(await fails(503)());
    await settle();
    expect(asked).toEqual([SESSION, LOTS, SESSION]);
    expect(isShown()).toBe(false);
  });

  it("asks after a 403 to a change, but not after one to a read", async () => {
    const { asked, api } = await open({ [LOTS]: fails(403) });
    await api.GET("/api/v1/lots");
    await settle();
    expect(asked).toEqual([LOTS]);
    await (api as unknown as { POST: (path: string) => Promise<unknown> }).POST(LOTS);
    await settle();
    expect(asked).toEqual([LOTS, LOTS, SESSION]);
    expect(isShown()).toBe(true);
  });

  it("hides the figures if there is no answer after a refused request", async () => {
    const { answering, api } = await open({ [LOTS]: signedOut });
    answering[SESSION] = fails(503);
    await api.GET("/api/v1/lots");
    expect(await screen.findByRole("alert")).toHaveTextContent("finWorkHorse can't be reached");
    expect(isShown()).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reload).toHaveBeenCalledExactlyOnceWith(); // only this empties the memory
  });
});

describe("telling the other tabs", () => {
  const confirmed: Answer = () => new Response(null, { status: 204 });
  const signOut = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await settle();
  };
  const leavePage = () => window.dispatchEvent(new Event("pagehide"));

  it.each<[string, Answer, string[]]>([
    ["confirmed", confirmed, ["changed"]],
    ["not confirmed, but may still go through", fails(503), ["maybe", "soon"]],
  ])("tells them about a sign-out that was %s", async (_, answer, messages) => {
    await open({ [SIGN_OUT]: answer });
    await signOut();
    leavePage();
    expect(Channel.sent).toEqual(messages);
    expect(JSON.stringify([{ ...sessionStorage }, { ...localStorage }])).not.toMatch(/secret/);
  });

  it("tells them when the answer to a sign-out comes after the time limit", async () => {
    const { answering } = await open();
    const answer = hold(answering, SIGN_OUT);
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await vi.advanceTimersByTimeAsync(10_000);
    vi.useRealTimers();
    expect(await screen.findByRole("alert")).toHaveTextContent("You may still be signed in");
    expect(Channel.sent).toEqual(["maybe", "soon"]);
    leavePage();
    answer(await confirmed());
    await settle();
    leavePage();
    expect(Channel.sent).toEqual(["maybe", "soon", "soon", "changed"]);
  });

  it("tells them when the page is closed before the answer to a sign-out", async () => {
    const { answering } = await open();
    leavePage();
    expect(Channel.sent).toEqual([]);
    hold(answering, SIGN_OUT);
    await signOut();
    leavePage();
    expect(Channel.sent).toEqual(["soon"]);
  });

  it("asks 2 and 12 seconds after such a message, because the API may still be busy", async () => {
    const { asked, answering } = await open();
    vi.useFakeTimers({ toFake: ["setTimeout"] });
    fromAnotherTab("soon");
    await vi.advanceTimersByTimeAsync(1900);
    expect(asked).toEqual([]);
    await vi.advanceTimersByTimeAsync(200);
    expect(asked).toEqual([SESSION]);
    expect(isShown()).toBe(true);
    answering[SESSION] = signedOut;
    await vi.advanceTimersByTimeAsync(10_000);
    vi.useRealTimers();
    await settle();
    expect(asked).toEqual([SESSION, SESSION]);
    expect(isShown()).toBe(false);
  });

  it("tells them at every start, before the API has answered, unless the app restarted itself", async () => {
    // A sign-in may have ended there: also in a new tab, after a reload, or without an answer.
    const { reload: restart } = await vi.importActual<typeof import("./reload")>("./reload");
    for (const address of ["/", "/risk", "/sign-in?error=unavailable"]) {
      const { told } = await open({ [SESSION]: silence }, address, /Loading…/);
      expect(told).toEqual(["maybe"]);
    }
    vi.spyOn(console, "error").mockReturnValue(); // jsdom can't reload
    restart();
    const { state } = window.history;
    expect((await open({ [SESSION]: silence }, "/", /Loading…/, state)).told).toEqual([]);
    // Only once: the next reload is a person's.
    const next: unknown = window.history.state;
    expect((await open({ [SESSION]: silence }, "/", /Loading…/, next)).told).toEqual(["maybe"]);
  });

  it.each([["changed", false], ["maybe", true]] as const)(
    "heeds a message that arrived while the app was starting: %s",
    async (message, stays) => {
      const answering: Record<string, Answer> = {};
      const answer = hold(answering, SESSION);
      await open(answering, "/", /Loading…/);
      const asked = fakeApi({ [SESSION]: fails(503) });
      fromAnotherTab(message);
      answer(await session()()); // which was true before the message
      await settle();
      expect(isShown()).toBe(stays);
      expect(asked).toEqual(stays ? [SESSION] : []);
      expect(reload).toHaveBeenCalledTimes(stays ? 0 : 1);
    },
  );

  it.each(["a reload while it is asked", "Back to the app"])("checks its own unclear sign-out too, after %s", async (way) => {
    const { reload: restart } = await vi.importActual<typeof import("./reload")>("./reload");
    vi.spyOn(console, "error").mockReturnValue(); // jsdom can't reload
    const { answering } = await open({ [SIGN_OUT]: fails(503) });
    if (way !== "Back to the app") hold(answering, SIGN_OUT);
    await signOut();
    if (way === "Back to the app") restart();
    const { state } = window.history; // Before the page closes: after that, browsers keep no change.
    vi.useFakeTimers({ toFake: ["setTimeout"], shouldAdvanceTime: true });
    const { answering: later, told } = await open({}, "/risk", /Total/, state);
    expect(told).toEqual([]);
    later[SESSION] = signedOut;
    await vi.advanceTimersByTimeAsync(12_000);
    vi.useRealTimers();
    await settle();
    expect(isShown()).toBe(false);
  });

  it.each(["then another message", "then Try again"])(
    "doesn't forget a closed page's sign-out that it heard while starting: %s",
    async (then) => {
      const answering: Record<string, Answer> = { [SESSION]: fails(503) };
      const answer = then === "then Try again" ? undefined : hold(answering, SESSION);
      await open(answering, "/", answer ? /Loading…/ : /can't be reached/);
      const asked: Record<string, Answer> = { [SESSION]: session() };
      fakeApi(asked);
      vi.useFakeTimers({ toFake: ["setTimeout"] });
      fromAnotherTab("soon");
      if (answer) fromAnotherTab("maybe");
      else fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      answer?.(await session()());
      await vi.waitFor(() => { expect(isShown()).toBe(true); });
      await vi.advanceTimersByTimeAsync(3000);
      expect(isShown()).toBe(true);
      asked[SESSION] = signedOut;
      await vi.advanceTimersByTimeAsync(10_000);
      vi.useRealTimers();
      await settle();
      expect(isShown()).toBe(false);
    },
  );

  it.each([
    ["is missing", undefined],
    ["is blocked", function () { throw new DOMException("blocked", "SecurityError"); }],
  ])("still checks when the tab is shown if BroadcastChannel %s", async (_, channel) => {
    vi.stubGlobal("BroadcastChannel", channel);
    const { answering } = await open();
    answering[SESSION] = signedOut;
    showTab();
    await settle();
    expect(isShown()).toBe(false);
  });
});

describe("an answer that isn't for this tab's session", () => {
  const SECRET = "987,654.32";
  /** Another person's answer, with their text wherever an answer can carry some. */
  const theirs = (status: number, mark = "mark-2"): Answer => () =>
    new Response(JSON.stringify({ detail: SECRET }), {
      status, statusText: SECRET, headers: { [MARK]: mark, "X-Other": SECRET },
    });
  /** Everything that a page gets. */
  const all = ({ data, error, response }: { data?: unknown; error?: unknown; response: Response }) =>
    JSON.stringify([data, error, response.status, response.statusText, response.url, [...response.headers]]);
  const STATUSES = [200, 401, 403, 404, 422, 500, 503];

  it.each(STATUSES)("never reaches the page, which is hidden before it can go on: %i", async (status) => {
    vi.stubGlobal("BroadcastChannel", undefined);
    const said = (["log", "info", "warn", "error", "debug"] as const).map((name) => vi.spyOn(console, name));
    const { asked, answering, api } = await open({ [LOTS]: theirs(status) });
    answering[SESSION] = session("mark-2");
    let shown: boolean | undefined;
    const answer = await api.GET("/api/v1/lots").finally(() => (shown = isShown()));
    expect(shown).toBe(false);
    expect(answer.data).toBeUndefined();
    expect(all(answer)).toBe(
      '[null,{"detail":"This answer was for another session"},502,"","",[["content-type","application/json"]]]',
    );
    await settle();
    expect(asked).toEqual([LOTS, SESSION]);
    expect(reload).toHaveBeenCalledExactlyOnceWith();
    expect(document.documentElement.outerHTML).not.toContain(SECRET);
    said.forEach((spy) => { expect(spy).not.toHaveBeenCalled(); });
  });

  it.each([
    ["nobody is signed in", signedOut, 1, /Loading…/],
    ["the session is the same", session(), 0, /can't be reached/],
    ["there is no answer", fails(503), 0, /can't be reached/],
  ] as const)("restarts only if the API confirms it: %s", async (_, check, restarts, shows) => {
    const { asked, answering, api } = await open({ [LOTS]: theirs(200) });
    answering[SESSION] = check;
    await Promise.all([1, 2, 3].map(() => api.GET("/api/v1/lots")));
    await settle();
    expect(asked).toEqual([LOTS, LOTS, LOTS, SESSION]);
    expect(reload).toHaveBeenCalledTimes(restarts);
    expect(isShown()).toBe(false);
    expect(screen.getByRole("main")).toHaveTextContent(shows);
  });

  it.each(STATUSES)("never reaches the page without a mark either, and the tab asks: %i", async (status) => {
    const { asked, answering, api } = await open({ [LOTS]: theirs(status, "none") });
    const answers = await Promise.all([1, 2, 3].map(() => api.GET("/api/v1/lots")));
    answers.forEach((answer) => {
      expect(answer.error).toEqual({ detail: "This answer didn't come from the API" });
      expect(all(answer)).not.toContain(SECRET);
    });
    await settle();
    expect(asked).toEqual([LOTS, LOTS, LOTS, SESSION]);
    expect(isShown()).toBe(true);
    answering[SESSION] = session("mark-2");
    await api.GET("/api/v1/lots");
    await settle();
    expect(isShown()).toBe(false);
    expect(reload).toHaveBeenCalledExactlyOnceWith();
  });

  it("stays in an outage, and makes up for the check afterwards", async () => {
    const { asked, answering, api } = await open();
    const outage: Answer = () => new Response("", { status: 502, headers: { [MARK]: "none" } });
    Object.assign(answering, { [LOTS]: outage, [SESSION]: outage });
    const { error } = await api.GET("/api/v1/lots");
    expect(error).toBeDefined();
    await settle();
    expect(isShown()).toBe(true);
    Object.assign(answering, { [LOTS]: ok, [SESSION]: session() });
    await api.GET("/api/v1/lots");
    await settle();
    expect(asked).toEqual([LOTS, SESSION, LOTS, SESSION]);
    expect(isShown()).toBe(true);
    expect(reload).not.toHaveBeenCalled();
  });

  it("hides if a 401 comes during the check that an outage caused, and that gets no answer", async () => {
    const { asked, answering, api } = await open({ [LOTS]: theirs(502, "none") });
    const [refused, check] = [hold(answering, "/api/v1/transactions"), hold(answering, SESSION)];
    const slow = api.GET("/api/v1/transactions");
    await api.GET("/api/v1/lots");
    refused(await signedOut());
    await slow;
    check(await fails(503)());
    await settle();
    expect(asked).toEqual(["/api/v1/transactions", LOTS, SESSION]);
    expect(isShown()).toBe(false);
  });

  it("hides after a 401 without a mark if there is no answer", async () => {
    const { answering, api } = await open({ [LOTS]: theirs(401, "none") });
    answering[SESSION] = fails(503);
    await api.GET("/api/v1/lots");
    await settle();
    expect(isShown()).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it("is told by the session that the request was for, not by when the answer comes", async () => {
    const { asked, answering, api } = await open();
    const answer = hold(answering, LOTS);
    const slow = api.GET("/api/v1/lots");
    await settle();
    answering[SESSION] = session("mark-2"); // now another person signs in
    answer(Response.json({ ours: true }));
    expect((await slow).data).toEqual({ ours: true });
    expect(asked).toEqual([LOTS]);
  });

  it("is still refused after a sign-out that found another session", async () => {
    const { answering, api } = await open({ [SIGN_OUT]: fails(403), [LOTS]: theirs(200) });
    answering[SESSION] = session("mark-2");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await settle();
    expect((await api.GET("/api/v1/lots")).data).toBeUndefined();
    // Nor can this page change the other person's data: the API refuses its old token.
    await (api as unknown as { POST: (path: string) => Promise<unknown> }).POST(LOTS);
    const sent = vi.mocked(fetch).mock.calls.map(([request]) => (request as Request).headers.get("X-CSRF-Token"));
    expect(sent.filter(Boolean)).toEqual(["token of mark-1", "token of mark-2", "token of mark-1"]);
  });

  it("is still refused, and this page's token kept, when the page asks again and finds another session", async () => {
    const { answering, api } = await open({ [LOTS]: theirs(200) });
    answering[SESSION] = session("mark-2");
    const { checkSession } = await import("./api");
    await checkSession();
    expect((await api.GET("/api/v1/lots")).data).toBeUndefined();
    await (api as unknown as { POST: (path: string) => Promise<unknown> }).POST(LOTS);
    const [change] = vi.mocked(fetch).mock.lastCall ?? [];
    expect((change as Request).headers.get("X-CSRF-Token")).toBe("token of mark-1");
  });

  it("doesn't open the app, and doesn't restart it, when the session has no mark", async () => {
    await open({ [SESSION]: session("none") }, "/", /can't be reached/);
    await settle();
    expect(isShown()).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });
});
