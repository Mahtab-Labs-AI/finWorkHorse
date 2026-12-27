type Failure = { title: string; text: string };

/** One entry per code that the API sends (docs/architecture.md, Sign-in sessions). */
const FAILURES = new Map<string | undefined, Failure>([
  ["try_again", {
    title: "Sign-in didn't finish",
    text: "It may have taken more than 10 minutes, or been opened twice. Try again.",
  }],
  ["cancelled", {
    title: "Sign-in was cancelled",
    text: "Nothing has changed. You can sign in when you're ready.",
  }],
  // Also for an email address that isn't verified: the API has one code for both.
  ["not_allowed", {
    title: "This account can't sign in here",
    text:
      "finWorkHorse is invite-only. Use the account that was invited, and check that its email address is verified. " +
      "Otherwise ask the person who runs this app.",
  }],
  ["mfa_required", {
    title: "A second sign-in step is needed",
    text: "This app only accepts a sign-in with a second step. Turn it on in the account you sign in with, then try again.",
  }],
  ["unavailable", {
    title: "Sign-in isn't available right now",
    text: "The sign-in provider or this app didn't answer as expected. Wait a minute, then try again.",
  }],
]);

/** After any failure the API returns to /sign-in?error=…. The code is only looked up, never shown. */
export function signInFailure(): Failure | undefined {
  if (window.location.pathname !== "/sign-in") return undefined;
  const codes = new URLSearchParams(window.location.search).getAll("error");
  if (codes.length === 0) return undefined;
  const known = codes.length === 1 ? FAILURES.get(codes[0]) : undefined;
  return known ?? { title: "Sign-in didn't work", text: "Try again." };
}
