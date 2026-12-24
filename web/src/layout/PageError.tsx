import { useRouter } from "@tanstack/react-router";

import { ErrorState } from "../components/states";
import { Page } from "./Page";

/** Replaces a page that crashed. The error itself goes to the console only. */
export function PageError() {
  const router = useRouter();
  const retry = () => {
    // The button is about to disappear, so keep keyboard users in the page area.
    document.getElementById("page")?.focus();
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
