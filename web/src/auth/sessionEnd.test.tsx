import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type Answer, fakeApi, SESSION, SESSION_INFO, signedOut } from "../test/fakeApi";

const reload = vi.hoisted(() => vi.fn());
vi.mock("./reload", () => ({ reload }));

const LOTS = "/api/v1/lots";
const FIGURE = "123,456.78";
const ok: Answer = () => Response.json({});
const fails = (status: number): Answer => () => new Response("", { status });
// Other numbers than the real ones: the clock must use what the API says.
const session = (csrf_token = "secret-1"): Answer => () =>
  Response.json({ ...SESSION_INFO, csrf_token, idle_seconds: 100, seconds_left: 1000 });

// `wall` is the system's clock. `steady` can't be set, but stops on some computers while they sleep.
const passed = { wall: 0, steady: 0 };
function pass(wall: number, steady = wall) {
  passed.wall += wall * 1000;
  passed.steady += steady * 1000;
}
const tick = () => vi.advanceTimersByTime(1000);
const showTab = () => document.dispatchEvent(new Event("visibilitychange"));

/** The app with a made-up figure, as a browser starts it. Returns the paths asked for, and the client. */
async function open(answers: Record<string, Answer> = {}, address = "/risk") {
  cleanup();
  window.history.replaceState(null, "", address);
  vi.resetModules();
  const answering: Record<string, Answer> = { [SESSION]: session(), [LOTS]: ok, ...answers };
  const asked = fakeApi(answering);
  const { SessionGate } = await import("./SessionGate");
  const { api } = await import("../api/client");
  render(<SessionGate><p>Total ${FIGURE}</p></SessionGate>);
  await screen.findByText(/Total/);
  await settle(); // React starts the clock just after the figure is on the page.
  asked.length = 0;
  return { asked, answering, api };
}

/** Holds the next answer back until it is given. */
function hold(answering: Record<string, Answer>, path: string) {
  let give: (response: Response) => void = () => undefined;
  answering[path] = () => new Promise((resolve) => (give = resolve));
  return (response: Response) => { give(response); };
}

const isShown = () => document.documentElement.outerHTML.includes(FIGURE);
/** Lets every answer that is on its way arrive. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

beforeEach(() => {
  reload.mockReset();
  sessionStorage.clear();
  Object.assign(passed, { wall: 0, steady: 0 });
  const [date, steady] = [Date.now.bind(Date), performance.now.bind(performance)];
  vi.spyOn(Date, "now").mockImplementation(() => date() + passed.wall);
  vi.spyOn(performance, "now").mockImplementation(() => steady() + passed.steady);
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
});

afterEach(() => {
  vi.useRealTimers();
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
    ["another session", session("secret-2"), "ends"],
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

  it.each(["a refused request", "showing the tab"])("asks once more after %s during a check", async (event) => {
    const { asked, answering, api } = await open({ [LOTS]: signedOut });
    const answer = hold(answering, SESSION);
    showTab();
    await settle();
    answering[SESSION] = signedOut;
    if (event === "showing the tab") showTab();
    else await api.GET("/api/v1/lots");
    answer(await session()()); // which was true before the event
    await settle();
    expect(asked.filter((path) => path === SESSION)).toHaveLength(2);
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
