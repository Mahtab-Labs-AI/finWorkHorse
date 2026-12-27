import { ErrorState, LoadingState } from "../components/states";
import { Standalone } from "../layout/Standalone";
import { reload } from "./reload";

/** Takes the app's place from the moment someone signs out, so its figures are gone at once. */
export function LeavingPage({ failed, onRetry }: { failed: boolean; onRetry: () => void }) {
  return (
    <Standalone title="Sign out">
      {failed ? (
        <>
          <ErrorState title="You may still be signed in" onRetry={onRetry}>
            The app couldn't confirm the sign-out. Try again before you leave this computer.
          </ErrorState>
          <button
            type="button"
            onClick={() => {
              reload();
            }}
            className="cursor-pointer self-start text-accent underline"
          >
            Back to the app
          </button>
        </>
      ) : (
        <LoadingState label="Signing out…" />
      )}
    </Standalone>
  );
}
