import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AREAS } from "../layout/areas";
import { fakeApi, providers, PROVIDERS, SESSION, signedIn, signedOut, silence } from "../test/fakeApi";
import { openApp } from "../test/openApp";

const heading = (name: string) => screen.findByRole("heading", { level: 2, name });

function expectNothingOfTheApp() {
  expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  expect(screen.queryByText(/Nothing to show yet/)).not.toBeInTheDocument();
}

describe("before anyone is known to be signed in", () => {
  it("shows no menu and no page until the API has answered", async () => {
    let answer: (response: Response) => void = () => undefined;
    const asked = fakeApi({ [SESSION]: () => new Promise((resolve) => (answer = resolve)) });
    await openApp("/risk");
    await vi.waitFor(() => expect(asked).toEqual([SESSION]));
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    expect(document.title).toBe("Loading · finWorkHorse");
    expectNothingOfTheApp();

    answer(await signedIn());
    expect(await heading("Risk")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  });

  it.each([...AREAS.map(({ path }) => path), "/nowhere"])(
    "shows only the sign-in page at %s, and asks for no data",
    async (path) => {
      const asked = fakeApi({ [SESSION]: signedOut, [PROVIDERS]: providers("google") });
      await openApp(path);
      expect(await heading("Sign in")).toBeInTheDocument();
      expect(await screen.findByRole("link", { name: "Sign in with Google" })).toBeInTheDocument();
      expect(document.title).toBe("Sign in · finWorkHorse");
      expectNothingOfTheApp();
      expect(asked).toEqual([SESSION, PROVIDERS]);
      expect(window.location.pathname).toBe(path);
    },
  );

  it.each<[string, () => Response]>([
    ["no connection", () => { throw new TypeError("Failed to fetch"); }],
    ["502 from the proxy", () => new Response("", { status: 502 })],
    ["503, when Redis is down", () => Response.json({ detail: "secret host" }, { status: 503 })],
    ["a web page instead of JSON", () => new Response("<!doctype html>")],
    ["JSON that isn't a session", () => Response.json({})],
  ])("says that the app can't be reached, not signed out: %s", async (_, answer) => {
    const asked = fakeApi({ [SESSION]: answer });
    await openApp("/risk");
    expect(await screen.findByRole("alert")).toHaveTextContent("finWorkHorse can't be reached");
    expect(document.body).not.toHaveTextContent(/sign|secret/i);
    expectNothingOfTheApp();
    expect(asked).toEqual([SESSION]);
  });

  it.each([
    ["finWorkHorse can't be reached", { [SESSION]: silence }],
    ["Sign-in can't be loaded", { [SESSION]: signedOut, [PROVIDERS]: silence }],
  ])("gives up after 10 seconds without an answer: %s", async (message, answers) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const asked = fakeApi(answers);
      await openApp("/risk");
      await vi.waitFor(() => expect(asked).toEqual(Object.keys(answers)));
      await vi.advanceTimersByTimeAsync(9_000);
      expect(screen.getByRole("status")).toHaveTextContent(/^Loading/);
      await vi.advanceTimersByTimeAsync(1_500);
      expect(await screen.findByRole("alert")).toHaveTextContent(message);
    } finally {
      vi.useRealTimers();
    }
  });

  it("tries again when asked, and keeps keyboard users on the page", async () => {
    const answers = { [SESSION]: (): Response => new Response("", { status: 502 }) };
    const asked = fakeApi(answers);
    await openApp("/risk");
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    expect(screen.getByRole("main")).toHaveFocus();
    expect(await screen.findByRole("alert")).toBeInTheDocument();

    answers[SESSION] = signedIn as () => Response;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await heading("Risk")).toBeInTheDocument();
    expect(asked).toEqual([SESSION, SESSION, SESSION]);
  });
});

describe("the sign-in page", () => {
  it("offers one link per provider, to its own sign-in address", async () => {
    fakeApi({ [SESSION]: signedOut, [PROVIDERS]: providers("google", "constructor") });
    await openApp("/sign-in");
    await heading("Sign in");
    const links = await screen.findAllByRole("link", { name: /^Sign in with/ });
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/api/v1/auth/google/sign-in",
      "/api/v1/auth/constructor/sign-in",
    ]);
    // A provider we have no name for keeps its configured one.
    expect(links[1]).toHaveAccessibleName("Sign in with constructor");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says that sign-in isn't set up when there is no provider", async () => {
    fakeApi({ [SESSION]: signedOut, [PROVIDERS]: providers() });
    await openApp("/");
    expect(await screen.findByText("Sign-in isn't set up")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it.each<[string, () => Response]>([
    ["an outage", () => new Response("", { status: 502 })],
    ["an answer without a list", () => Response.json({ providers: "google" })],
  ])("offers to load the providers again after %s", async (_, answer) => {
    const answers: Record<string, () => Response> = {
      [SESSION]: signedOut as () => Response,
      [PROVIDERS]: answer,
    };
    fakeApi(answers);
    await openApp("/");
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign-in can't be loaded");

    answers[PROVIDERS] = providers("google") as () => Response;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: "Sign in with Google" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([
    ["try_again", "Sign-in didn't finish", "It may have taken more than 10 minutes, or been opened twice. Try again."],
    ["cancelled", "Sign-in was cancelled", "Nothing has changed. You can sign in when you're ready."],
    [
      "not_allowed",
      "This account can't sign in here",
      "finWorkHorse is invite-only. Use the account that was invited, and check that its email address is verified. " +
        "Otherwise ask the person who runs this app.",
    ],
    [
      "mfa_required",
      "A second sign-in step is needed",
      "This app only accepts a sign-in with a second step. Turn it on in the account you sign in with, then try again.",
    ],
    [
      "unavailable",
      "Sign-in isn't available right now",
      "The sign-in provider or this app didn't answer as expected. Wait a minute, then try again.",
    ],
  ])("explains a failed sign-in: %s", async (code, title, text) => {
    fakeApi({ [SESSION]: signedOut, [PROVIDERS]: providers("google") });
    await openApp(`/sign-in?error=${code}`);
    expect((await screen.findByRole("alert")).textContent).toBe(title + text);
    expect(await screen.findByRole("link", { name: "Sign in with Google" })).toBeInTheDocument();
  });

  it.each([
    ["unknown", "made-up", "made-up"],
    ["empty", "", "error="],
    ["repeated", "cancelled&error=cancelled", "cancelled"],
    ["another spelling", "Cancelled", "Cancelled"],
    ["script-like", "<script>made-up</script>", "made-up"],
    ["encoded", "%3Cimg src=x onerror=made-up%3E", "made-up"],
    ["very long", "made-up".repeat(5000), "made-up"],
    ["of every object", "constructor", "constructor"],
    ["of every object", "__proto__", "__proto__"],
    ["of every object", "toString", "toString"],
  ])("gives the general message for a code that is %s, and never shows it", async (_, code, text) => {
    fakeApi({ [SESSION]: signedOut, [PROVIDERS]: providers("google") });
    await openApp(`/sign-in?error=${code}`);
    expect((await screen.findByRole("alert")).textContent).toBe("Sign-in didn't workTry again.");
    await screen.findByRole("link", { name: "Sign in with Google" });
    expect(document.documentElement.outerHTML).not.toContain(text);
  });

  it("opens Overview for someone who is already signed in", async () => {
    fakeApi({ [SESSION]: signedIn });
    await openApp("/sign-in");
    expect(await heading("Overview")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/");
  });

  it("offers the way back when a sign-in failed but the old session is still there", async () => {
    const asked = fakeApi({ [SESSION]: signedIn });
    await openApp("/sign-in?error=cancelled");
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign-in was cancelled");
    expect(screen.getByText("You're still signed in.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Overview" })).toHaveAttribute("href", "/");
    expectNothingOfTheApp();
    expect(asked).toEqual([SESSION]);
  });
});
