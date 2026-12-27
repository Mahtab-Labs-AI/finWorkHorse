import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AREAS } from "../layout/areas";
import {
  type Answer, fakeApi, providers, PROVIDERS, SESSION, SESSION_INFO, SIGN_OUT, signedIn, signedOut, silence,
} from "../test/fakeApi";
import { openApp } from "../test/openApp";

const reload = vi.hoisted(() => vi.fn());
vi.mock("./reload", () => ({ reload }));

const done: Answer = () => new Response(null, { status: 204 });
const refused: Answer = () => Response.json({ detail: "wrong token" }, { status: 403 });
const outage: Answer = () => new Response("", { status: 503 });

/** Gives each answer once, then keeps giving the last one. */
const inTurn = (...answers: Answer[]): Answer => {
  let next = 0;
  return () => (answers[Math.min(next++, answers.length - 1)] ?? outage)();
};
const session = (csrf_token: string): Answer => () => Response.json({ ...SESSION_INFO, csrf_token });
const posts = () =>
  vi.mocked(fetch).mock.calls
    .map(([request]) => request as Request)
    .filter((request) => request.method === "POST");
const tokensSent = () => posts().map((request) => request.headers.get("X-CSRF-Token"));

const press = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

async function signOutOf(address: string, answers: Record<string, Answer>) {
  const asked = fakeApi({ [SESSION]: signedIn, ...answers });
  await openApp(address);
  await screen.findByRole("button", { name: "Sign out" });
  press("Sign out");
  return asked;
}

function expectNoFigures() {
  expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  expect(screen.queryByText(/Nothing to show yet/)).not.toBeInTheDocument();
}

beforeEach(() => {
  reload.mockReset();
});

describe("Sign out", () => {
  it.each([...AREAS.map(({ path }) => path), "/nowhere"])("is offered at %s", async (path) => {
    fakeApi({ [SESSION]: signedIn });
    await openApp(path);
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("hides the app before the answer, then starts again at the sign-in page", async () => {
    let answer: (response: Response) => void = () => undefined;
    const asked = await signOutOf("/risk", { [SIGN_OUT]: () => new Promise((resolve) => (answer = resolve)) });
    expect(screen.getByRole("status")).toHaveTextContent("Signing out…");
    expect(screen.getByRole("main")).toHaveFocus();
    expectNoFigures();
    expect(reload).not.toHaveBeenCalled();

    await vi.waitFor(() => expect(asked).toContain(SIGN_OUT));
    answer(await done());
    await waitFor(() => {
      expect(reload).toHaveBeenCalledExactlyOnceWith("/sign-in");
    });
    expectNoFigures();
    expect(tokensSent()).toEqual(["csrf-1"]);
    // The browser finishes it even if the person closes the tab at once.
    expect(posts()[0]?.keepalive).toBe(true);
  });

  it("counts a session that had already ended as signed out", async () => {
    await signOutOf("/risk", { [SIGN_OUT]: signedOut });
    await waitFor(() => {
      expect(reload).toHaveBeenCalledExactlyOnceWith("/sign-in");
    });
  });

  it("sends one request when pressed twice", async () => {
    fakeApi({ [SESSION]: signedIn, [SIGN_OUT]: silence });
    await openApp("/risk");
    const button = await screen.findByRole("button", { name: "Sign out" });
    act(() => {
      button.click();
      button.click();
    });
    await screen.findByRole("status");
    expect(tokensSent()).toHaveLength(1);
  });

  it("gets a new token after a 403 and tries once more", async () => {
    const asked = await signOutOf("/risk", {
      [SESSION]: inTurn(session("old"), session("new")),
      [SIGN_OUT]: inTurn(refused, done),
    });
    await waitFor(() => {
      expect(reload).toHaveBeenCalledExactlyOnceWith("/sign-in");
    });
    expect(tokensSent()).toEqual(["old", "new"]);
    expect(asked).toEqual([SESSION, SIGN_OUT, SESSION, SIGN_OUT]);
  });

  it.each<[string, Answer]>([
    ["a second 403", refused],
    ["an outage", outage],
    ["no connection", () => { throw new TypeError("Failed to fetch"); }],
    ["another server's page", () => new Response("<!doctype html>")],
  ])("says that the person may still be signed in after %s", async (_, answer) => {
    await signOutOf("/risk", { [SIGN_OUT]: answer });
    expect(await screen.findByRole("alert")).toHaveTextContent("You may still be signed in");
    expect(tokensSent().length).toBeLessThanOrEqual(2);
    expect(reload).not.toHaveBeenCalled();
    expectNoFigures();
  });

  it("confirms nothing when the API refuses the token and then the session", async () => {
    // Another tab signed in, and then the sign-in settings changed: the API still has that session.
    await signOutOf("/risk", { [SESSION]: inTurn(signedIn, signedOut), [SIGN_OUT]: refused });

    expect(await screen.findByRole("alert")).toHaveTextContent("You may still be signed in");
    expect(reload).not.toHaveBeenCalled();
    expectNoFigures();
  });

  it("gives up after 10 seconds without an answer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      await signOutOf("/risk", { [SIGN_OUT]: silence });
      await vi.advanceTimersByTimeAsync(9_000);
      expect(screen.getByRole("status")).toHaveTextContent("Signing out…");
      await vi.advanceTimersByTimeAsync(1_500);
      expect(await screen.findByRole("alert")).toHaveTextContent("You may still be signed in");
    } finally {
      vi.useRealTimers();
    }
  });

  it("can be tried again after a failure", async () => {
    await signOutOf("/risk", { [SIGN_OUT]: inTurn(outage, done) });
    await screen.findByRole("alert");
    press("Try again");
    expect(screen.getByRole("main")).toHaveFocus();
    await waitFor(() => {
      expect(reload).toHaveBeenCalledExactlyOnceWith("/sign-in");
    });
  });

  it("goes back to the app, or to the sign-in page if the session has in fact ended", async () => {
    await signOutOf("/risk", { [SIGN_OUT]: outage });
    await screen.findByRole("alert");
    expectNoFigures();
    press("Back to the app");
    // Only a new start asks again who is signed in.
    expect(reload).toHaveBeenCalledExactlyOnceWith();
    expect(window.location.pathname).toBe("/risk");
    expectNoFigures();

    fakeApi({ [SESSION]: signedOut, [PROVIDERS]: providers("google") });
    await openApp(window.location.pathname);
    expect(await screen.findByRole("heading", { level: 2, name: "Sign in" })).toBeInTheDocument();
  });

  it("starts again when Back shows a page that the browser kept in memory", async () => {
    fakeApi({ [SESSION]: signedIn });
    await openApp("/risk");
    await screen.findByRole("button", { name: "Sign out" });
    const show = (persisted: boolean) =>
      window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted }));
    act(() => void show(false));
    expect(reload).not.toHaveBeenCalled();
    // Not in act(): the figures must be gone before the browser paints, not after the next render.
    show(true);
    expectNoFigures();
    expect(reload).toHaveBeenCalledExactlyOnceWith();
  });

  it("writes no token to storage, the address or the console", async () => {
    const spies = [
      vi.spyOn(Storage.prototype, "setItem"),
      vi.spyOn(window.history, "pushState"),
      vi.spyOn(window.history, "replaceState"),
      ...(["log", "info", "debug", "warn", "error"] as const).map((name) => vi.spyOn(console, name)),
    ];
    await signOutOf("/risk", {
      [SESSION]: inTurn(session("secret-1"), session("secret-2")),
      [SIGN_OUT]: inTurn(refused, outage, refused, done),
    });
    await screen.findByRole("alert");
    press("Try again");
    await waitFor(() => {
      expect(reload).toHaveBeenCalled();
    });
    // The other session's token is never kept, so each try fetches it again.
    expect(tokensSent()).toEqual(["secret-1", "secret-2", "secret-1", "secret-2"]);
    const written = JSON.stringify([spies.map((spy) => spy.mock.calls), reload.mock.calls]);
    expect(written).not.toContain("secret-");
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie])).not.toContain("secret-");
    expect(window.location.href).not.toContain("secret-");
    expect(document.documentElement.outerHTML).not.toContain("secret-");
    vi.restoreAllMocks();
  });
});
