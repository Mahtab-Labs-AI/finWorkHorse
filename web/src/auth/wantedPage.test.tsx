import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeApi, providers, PROVIDERS, SESSION, signedIn, signedOut } from "../test/fakeApi";
import { openApp } from "../test/openApp";

const KEY = "wanted-page";
const heading = (name: string) => screen.findByRole("heading", { level: 2, name });
const address = () => window.location.pathname + window.location.search;
// jsdom can't leave the page, and the press is what matters here.
const stay = (event: Event) => {
  event.preventDefault();
};

async function pressSignIn(at: string, provider = "google") {
  fakeApi({ [SESSION]: signedOut, [PROVIDERS]: providers(provider) });
  await openApp(at);
  fireEvent.click(await screen.findByRole("link", { name: /^Sign in with/ }));
}

/** The API always returns to the start page. */
async function comeBackSignedIn(at = "/") {
  fakeApi({ [SESSION]: signedIn });
  await openApp(at);
  await screen.findByRole("navigation", { name: "Main" });
}

beforeEach(() => {
  sessionStorage.clear();
  window.addEventListener("click", stay);
});

afterEach(() => {
  window.removeEventListener("click", stay);
  vi.restoreAllMocks();
});

describe("coming back to the wanted page", () => {
  it.each([
    ["/risk?range=3m", "Risk", "/risk?range=3m"],
    ["/transactions", "Transactions", "/transactions"],
    ["/holdings/?range=max", "Holdings", "/holdings?range=max"],
    ["/?range=ytd", "Overview", "/?range=ytd"],
    ["/risk?range=1y", "Risk", "/risk"], // the default range is never in the address
    ["/risk?range=3m&range=1m", "Risk", "/risk"],
    ["/risk?range=made-up&note=private#text", "Risk", "/risk"],
  ])("opens %s again after signing in, once", async (at, name, expected) => {
    const write = vi.spyOn(Storage.prototype, "setItem");
    await pressSignIn(at);
    // One of our own addresses, and nothing else that stood in the address.
    expect(write.mock.calls).toEqual([[KEY, expected]]);

    const entries = window.history.length;
    await comeBackSignedIn();
    expect(await heading(name)).toBeInTheDocument();
    expect(address()).toBe(expected);
    expect(window.history.length).toBe(entries); // replaced, so Back doesn't return to it
    expect(sessionStorage).toHaveLength(0);

    await comeBackSignedIn();
    expect(await heading("Overview")).toBeInTheDocument();
    expect(address()).toBe("/");
  });

  it("works for every provider's button", async () => {
    await pressSignIn("/risk", "work");
    await comeBackSignedIn();
    expect(await heading("Risk")).toBeInTheDocument();
  });

  it("still knows the page after a failed sign-in and a second try", async () => {
    await pressSignIn("/risk?range=3m");
    await pressSignIn("/sign-in?error=cancelled");
    await comeBackSignedIn();
    expect(await heading("Risk")).toBeInTheDocument();
    expect(address()).toBe("/risk?range=3m");
  });

  it("opens Overview after signing in at /sign-in or at an unknown address", async () => {
    await pressSignIn("/sign-in");
    expect(sessionStorage).toHaveLength(0);

    await pressSignIn("/risk");
    await pressSignIn("/nowhere"); // forgets the older page
    expect(sessionStorage).toHaveLength(0);
    await comeBackSignedIn();
    expect(await heading("Overview")).toBeInTheDocument();
  });

  it.each([
    ["//other.example/risk"],
    ["https://other.example/risk"],
    ["/\\other.example"],
    ["javascript:alert(1)"],
    ["/nowhere"],
    ["/sign-in?error=cancelled"],
    ["/risk?range=2w"],
    ["/risk?range=3m&next=//other.example"],
    ["/risk#text"],
    [" /risk"],
    ["constructor"],
    [""],
    ['{"path":'],
  ])("opens Overview when something else was saved, and deletes it: %s", async (planted) => {
    sessionStorage.setItem(KEY, planted);
    await comeBackSignedIn();
    expect(await heading("Overview")).toBeInTheDocument();
    expect(address()).toBe("/");
    expect(sessionStorage).toHaveLength(0);
  });

  it("never replaces a page that was opened on purpose", async () => {
    for (const at of ["/holdings", "/?range=max"]) {
      sessionStorage.setItem(KEY, "/risk");
      await comeBackSignedIn(at);
      expect(address()).toBe(at);
      expect(sessionStorage).toHaveLength(0);
    }
  });

  it("forgets the page when an older session is still there, so the link opens Overview", async () => {
    sessionStorage.setItem(KEY, "/risk");
    fakeApi({ [SESSION]: signedIn });
    await openApp("/sign-in?error=cancelled");
    expect(await screen.findByRole("link", { name: "Go to Overview" })).toHaveAttribute("href", "/");
    expect(sessionStorage).toHaveLength(0);
  });

  it("keeps the page while the API can't be reached", async () => {
    sessionStorage.setItem(KEY, "/risk");
    fakeApi({ [SESSION]: () => new Response("", { status: 503 }) });
    await openApp("/");
    await screen.findByRole("alert");
    fakeApi({ [SESSION]: signedIn });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await heading("Risk")).toBeInTheDocument();
  });

  it("opens Overview when the browser blocks the storage", async () => {
    vi.spyOn(window, "sessionStorage", "get").mockImplementation(() => {
      throw new DOMException("The operation is insecure.", "SecurityError");
    });
    await pressSignIn("/risk");
    await comeBackSignedIn();
    expect(await heading("Overview")).toBeInTheDocument();
  });
});
