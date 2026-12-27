import type { ReactNode } from "react";

import { ErrorState, LoadingState } from "../components/states";
import { Standalone } from "../layout/Standalone";
import { checkSession } from "./api";
import { SignInPage } from "./SignInPage";
import { useLoad } from "./useLoad";

/** After any failure the API returns to /sign-in?error=…. The code itself is never shown. */
const signInFailed = () =>
  window.location.pathname === "/sign-in" && new URLSearchParams(window.location.search).has("error");

async function chooseScreen() {
  const status = await checkSession();
  if (status !== "signed-in") return status;
  // A failed sign-in leaves an older session alone. Back after a later success comes here too.
  if (signInFailed()) return "still-signed-in";
  if (window.location.pathname === "/sign-in") window.history.replaceState(null, "", "/");
  return status;
}

/** Shows the app only once the API says that someone is signed in, so no page loads before that. */
export function SessionGate({ children }: { children: ReactNode }) {
  const [screen, retry] = useLoad(chooseScreen);
  switch (screen) {
    case "signed-in":
      return children;
    case "signed-out":
      return <SignInPage failed={signInFailed()} />;
    case "still-signed-in":
      return (
        <Standalone title="Sign in">
          <ErrorState title="Sign-in didn't work">You're still signed in.</ErrorState>
          <a href="/" className="self-start text-accent underline">
            Go to Overview
          </a>
        </Standalone>
      );
    case "unreachable":
      return (
        <Standalone title="Something went wrong">
          <ErrorState title="finWorkHorse can't be reached" onRetry={retry}>
            Check your connection, or wait a minute, then try again.
          </ErrorState>
        </Standalone>
      );
    default:
      return (
        <Standalone title="Loading">
          <LoadingState label="Loading…" />
        </Standalone>
      );
  }
}
