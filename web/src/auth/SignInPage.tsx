import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { Standalone } from "../layout/Standalone";
import { loadProviders } from "./api";
import googleButton from "./google-button.svg";
import { signInFailure } from "./signInFailure";
import { useLoad } from "./useLoad";
import { saveWantedPage } from "./wantedPage";

/** `stillSignedIn`: a failed sign-in leaves an older session alone. */
export function SignInPage({ stillSignedIn = false }: { stillSignedIn?: boolean }) {
  const failure = signInFailure();
  return (
    <Standalone title="Sign in">
      {failure && <ErrorState title={failure.title}>{failure.text}</ErrorState>}
      {stillSignedIn ? (
        <>
          <p>You're still signed in.</p>
          <a href="/" className="self-start text-accent underline">
            Go to Overview
          </a>
        </>
      ) : (
        <Providers />
      )}
    </Standalone>
  );
}

function Providers() {
  const [providers, retry] = useLoad(loadProviders);
  if (providers === undefined) return <LoadingState label="Loading sign-in…" />;
  if (providers === null) {
    return (
      <ErrorState title="Sign-in can't be loaded" onRetry={retry}>
        Check your connection, or wait a minute, then try again.
      </ErrorState>
    );
  }
  if (providers.length === 0) {
    return (
      <EmptyState title="Sign-in isn't set up">
        The person who runs this app has to turn on a sign-in provider: see AUTH_PROVIDERS in .env.example.
      </EmptyState>
    );
  }
  return (
    <>
      <ul className="flex flex-col items-start gap-stack">
        {providers.map((provider) => (
          <li key={provider}>
            <ProviderLink provider={provider} />
          </li>
        ))}
      </ul>
      <p className="text-label text-ink-muted">
        You are signed out after 1 hour without use, and always after 12 hours.
      </p>
    </>
  );
}

/** An ordinary link, because the browser itself has to go to the provider and back. */
function ProviderLink({ provider }: { provider: string }) {
  const href = `/api/v1/auth/${encodeURIComponent(provider)}/sign-in`;
  if (provider === "google") {
    return (
      <a href={href} onClick={saveWantedPage} className="block rounded">
        {/* Google's own button, unchanged: developers.google.com/identity/branding-guidelines */}
        <img src={googleButton} width={180} height={40} alt="Sign in with Google" />
      </a>
    );
  }
  return (
    <a
      href={href}
      onClick={saveWantedPage}
      className="block rounded bg-accent px-3 py-2 text-label text-accent-ink"
    >
      Sign in with {provider}
    </a>
  );
}
