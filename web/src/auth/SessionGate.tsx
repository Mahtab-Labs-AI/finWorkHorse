import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { Standalone } from "../layout/Standalone";
import { checkSession, compareSession, signOut } from "./api";
import { LeavingPage } from "./LeavingPage";
import { tellAboutStart, tellOtherTabs } from "./otherTabs";
import { reload } from "./reload";
import { signInFailure } from "./signInFailure";
import { SignInPage } from "./SignInPage";
import { SignOutContext } from "./signOutContext";
import { useLoad } from "./useLoad";
import { type Ending, useSessionEnd } from "./useSessionEnd";
import { takeWantedPage } from "./wantedPage";

async function chooseScreen() {
  tellAboutStart(); // Before asking: the browser may already have another person's session.
  const status = await checkSession();
  if (status !== "signed-in") return status;
  const wanted = takeWantedPage(); // Always, so an old one can't surprise anyone later.
  // A failed sign-in leaves an older session alone. Back after a later success comes here too.
  if (signInFailure()) return "still-signed-in";
  const { pathname, search } = window.location;
  if (pathname === "/sign-in") window.history.replaceState(null, "", "/");
  // The API returns to "/" after a sign-in. Replaced, so Back doesn't stop there.
  else if (wanted && pathname + search === "/") window.history.replaceState(null, "", wanted);
  return status;
}

/** Without an address, and so without the click event that a button passes. */
const restart = () => {
  reload();
};

/** Shows the app only once the API says that someone is signed in, so no page loads before that. */
export function SessionGate({ children }: { children: ReactNode }) {
  const [screen, retry] = useLoad(chooseScreen);
  const [leaving, setLeaving] = useState<"asked" | "failed" | Ending>();
  const asking = useRef(false);

  const leave = async () => {
    if (asking.current) return;
    asking.current = true;
    setLeaving("asked");
    const confirmed = await signOut();
    asking.current = false;
    if (confirmed) reload("/sign-in");
    else {
      tellOtherTabs("maybe");
      tellOtherTabs("soon"); // The API may still be working on it.
      setLeaving("failed");
    }
  };

  const end = useCallback((ending: Ending) => {
    // At once, before the browser paints the old figures.
    flushSync(() => {
      setLeaving(ending);
    });
    if (ending === "ended") reload();
    if (ending !== "another") return;
    // Only the API can cause a restart. A cache that gives old answers would cause one after another.
    void compareSession().then((answer) => {
      if (answer === "ended") reload();
      else setLeaving("unreachable");
    });
  }, []);
  useSessionEnd(screen === "signed-in" && !leaving, end);

  // The pressed button is gone, so keep keyboard and screen-reader users on the page.
  useEffect(() => {
    if (leaving) document.getElementById("page")?.focus();
  }, [leaving]);

  // Back can show a page that the browser kept in memory, from before a sign-out.
  useEffect(() => {
    const onShow = (event: PageTransitionEvent) => {
      if (event.persisted) end("ended");
    };
    window.addEventListener("pageshow", onShow);
    return () => {
      window.removeEventListener("pageshow", onShow);
    };
  }, [end]);

  if (leaving === "asked" || leaving === "failed") {
    return <LeavingPage failed={leaving === "failed"} onRetry={() => void leave()} />;
  }
  switch (leaving ?? screen) {
    case "signed-in":
      return <SignOutContext.Provider value={() => void leave()}>{children}</SignOutContext.Provider>;
    case "signed-out":
      return <SignInPage />;
    case "still-signed-in":
      return <SignInPage stillSignedIn />;
    case "paused":
      return (
        <Standalone title="Welcome back">
          <EmptyState
            title="Your portfolio is hidden, because your session may have ended"
            action={
              <button
                type="button"
                onClick={restart}
                className="cursor-pointer rounded bg-accent px-3 py-1.5 text-label text-accent-ink"
              >
                Continue
              </button>
            }
          >
            Continue opens it again, or asks you to sign in.
          </EmptyState>
        </Standalone>
      );
    case "unreachable":
      return (
        <Standalone title="Something went wrong">
          <ErrorState title="finWorkHorse can't be reached" onRetry={leaving ? restart : retry}>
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
