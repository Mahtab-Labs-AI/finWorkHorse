import { useRouter } from "@tanstack/react-router";
import { useEffect, useRef } from "react";

import { ErrorState } from "../components/states";
import { Page } from "./Page";

/** Replaces a page that crashed. The error itself goes to the console only. */
export function PageError() {
  const router = useRouter();
  const retried = useRef(false);

  // A retry removes the focused button. Once its replacement is on screen, keep keyboard users there,
  // unless they moved on while it loaded.
  useEffect(
    () => () => {
      const focusLost = document.activeElement === document.body;
      if (retried.current && focusLost) document.getElementById("page")?.focus();
    },
    [],
  );

  const retry = () => {
    retried.current = true;
    void router.invalidate();
  };
  return (
    <Page title="Something went wrong">
      <ErrorState title="This page could not be shown" onRetry={retry}>
        Try again, or choose another page. If it keeps happening, reload the app.
      </ErrorState>
    </Page>
  );
}
