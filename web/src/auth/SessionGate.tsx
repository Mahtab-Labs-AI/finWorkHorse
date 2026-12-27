import { type ReactNode, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { ErrorState, LoadingState } from "../components/states";
import { Standalone } from "../layout/Standalone";
import { checkSession, signOut } from "./api";
import { LeavingPage } from "./LeavingPage";
import { reload } from "./reload";
import { SignInPage } from "./SignInPage";
import { SignOutContext } from "./signOutContext";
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
  const [leaving, setLeaving] = useState<"asked" | "failed" | "restarting">();
  const asking = useRef(false);

  const leave = async () => {
    if (asking.current) return;
    asking.current = true;
    setLeaving("asked");
    const confirmed = await signOut();
    asking.current = false;
    if (confirmed) reload("/sign-in");
    else setLeaving("failed");
  };

  // The pressed button is gone, so keep keyboard and screen-reader users on the page.
  useEffect(() => {
    if (leaving) document.getElementById("page")?.focus();
  }, [leaving]);

  // Back can show a page that the browser kept in memory, from before a sign-out.
  useEffect(() => {
    const onShow = (event: PageTransitionEvent) => {
      if (!event.persisted) return;
      // At once, before the browser paints the old figures.
      flushSync(() => {
        setLeaving("restarting");
      });
      reload();
    };
    window.addEventListener("pageshow", onShow);
    return () => {
      window.removeEventListener("pageshow", onShow);
    };
  }, []);

  if (leaving === "asked" || leaving === "failed") {
    return <LeavingPage failed={leaving === "failed"} onRetry={() => void leave()} />;
  }
  switch (leaving ?? screen) {
    case "signed-in":
      return <SignOutContext.Provider value={() => void leave()}>{children}</SignOutContext.Provider>;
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
