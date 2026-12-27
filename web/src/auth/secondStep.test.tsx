import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeApi, SESSION, SESSION_INFO, SIGN_OUT, signedOut, silence } from "../test/fakeApi";
import { openApp } from "../test/openApp";

const KEY = "fwh-second-step-hidden";
const DAY = 24 * 60 * 60 * 1000;
const daysAgo = (days: number) => new Date(Date.now() - days * DAY).toISOString();

const banner = () => screen.queryByRole("region", { name: "Protect your account with a second step." });
const hide = () => {
  fireEvent.click(screen.getByRole("button", { name: "Hide for 30 days" }));
};

/** Opens the app as someone whose provider didn't report a second step, and waits for the page. */
async function open(session: object = {}, address = "/risk") {
  fakeApi({ [SESSION]: () => Response.json({ ...SESSION_INFO, ...session }), [SIGN_OUT]: silence });
  await openApp(address);
  await screen.findByRole("button", { name: "Sign out" });
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("The 2-Step Verification banner", () => {
  it.each(["/", "/risk", "/nowhere"])("is shown at %s, before the page, and doesn't take the focus", async (path) => {
    await open({}, path);
    expect(banner()).toBeInTheDocument();
    expect(banner()?.compareDocumentPosition(screen.getByRole("main"))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(document.body).toHaveFocus();
  });

  it("links to Google's settings in a new tab, which gets no access to ours", async () => {
    await open();
    const link = screen.getByRole("link", { name: "Open Google's 2-Step Verification settings (new tab)" });
    expect(link).toHaveAttribute("href", "https://myaccount.google.com/signinoptions/two-step-verification");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("says only what the app knows", async () => {
    await open();
    expect(banner()).toHaveTextContent(
      "Google didn't tell us whether you used 2-Step Verification. If you haven't turned it on, you can do that in your Google account.",
    );
  });

  it("has no link for a provider that we have no address for", async () => {
    await open({ provider: "auth0" });
    expect(banner()).toHaveTextContent(
      "auth0 didn't tell us whether you used a second step. If you haven't turned one on, look in that account's security settings.",
    );
    expect(banner()?.querySelector("a")).toBeNull();
    expect(banner()).not.toHaveTextContent("Google");
  });

  it("isn't shown when the provider reported a second step", async () => {
    await open({ mfa_reported: true });
    expect(banner()).not.toBeInTheDocument();
  });

  it("goes away when hidden, moves the focus to the page, and saves only the date", async () => {
    await open();
    const before = Date.now();
    hide();
    expect(banner()).not.toBeInTheDocument();
    expect(screen.getByRole("main")).toHaveFocus();
    expect(Object.keys(localStorage)).toEqual([KEY]);
    const saved = localStorage.getItem(KEY) ?? "";
    expect(new Date(saved).toISOString()).toBe(saved);
    expect(Date.parse(saved)).toBeGreaterThanOrEqual(before);
  });

  it.each([
    ["hidden just now", daysAgo(0), false],
    ["hidden 29 days ago", daysAgo(29), false],
    ["hidden 30 days ago", daysAgo(30), true],
    ["a date in the future", daysAgo(-1), true],
    ["a damaged date", "soon", true],
    ["an empty value", "", true],
  ])("after a new start with %s", async (_, saved, shown) => {
    localStorage.setItem(KEY, saved);
    await open();
    expect(banner() !== null).toBe(shown);
  });

  it("can be hidden until the page is closed when storage is blocked", async () => {
    const blocked = () => {
      throw new DOMException("blocked", "SecurityError");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    await open();
    hide();
    expect(banner()).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Overview" }));
    await screen.findByRole("heading", { level: 2, name: "Overview" });
    expect(banner()).not.toBeInTheDocument();
  });

  it("isn't shown while signing out", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(screen.getByRole("status")).toHaveTextContent("Signing out…");
    expect(banner()).not.toBeInTheDocument();
  });

  it.each([
    ["the sign-in page", signedOut, "/", /can't be loaded/],
    ["a failed sign-in with an older session", () => Response.json(SESSION_INFO), "/sign-in?error=unavailable", /still signed in/],
    ["the paused page", () => Response.json({ ...SESSION_INFO, idle_seconds: 0 }), "/", /Your portfolio is hidden/],
  ])("isn't shown on %s", async (_, answer, address, shows) => {
    fakeApi({ [SESSION]: answer });
    await openApp(address);
    await screen.findByText(shows, {}, { timeout: 3000 }); // The clock looks once a second.
    expect(banner()).not.toBeInTheDocument();
  });
});
