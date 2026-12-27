import { useState } from "react";

import { providerWithoutSecondStep } from "./api";

const HIDDEN_KEY = "fwh-second-step-hidden";
const HIDDEN_MS = 30 * 24 * 60 * 60 * 1000;

function isHidden() {
  try {
    const age = Date.now() - Date.parse(localStorage.getItem(HIDDEN_KEY) ?? "");
    return age >= 0 && age < HIDDEN_MS; // False for a damaged or future date.
  } catch {
    return false; // Storage is blocked.
  }
}

/** Only the date, because the next person on this browser can read it. */
function saveHidden() {
  try {
    localStorage.setItem(HIDDEN_KEY, new Date().toISOString());
  } catch {
    // Storage is blocked: the banner is hidden until the page is closed or reloaded.
  }
}

/** Shown when the provider didn't report a second step. That doesn't mean that it is off, so never say so. */
export function SecondStepBanner() {
  const [hidden, setHidden] = useState(isHidden);
  const provider = providerWithoutSecondStep();
  if (hidden || provider === undefined) return null;

  const hide = () => {
    // The pressed button goes away, so keep keyboard and screen-reader users on the page.
    document.getElementById("page")?.focus();
    saveHidden();
    setHidden(true);
  };

  return (
    <section
      aria-labelledby="second-step"
      className="flex flex-wrap items-center gap-stack border-b border-line bg-surface px-page py-stack"
    >
      <div className="min-w-0 flex-1 basis-80 text-label">
        <p id="second-step" className="font-semibold">
          Protect your account with a second step.
        </p>
        <p className="text-ink-muted">
          {provider === "google"
            ? "Google didn't tell us whether you used 2-Step Verification. If you haven't turned it on, you can do that in your Google account."
            : `${provider} didn't tell us whether you used a second step. If you haven't turned one on, look in that account's security settings.`}
        </p>
      </div>
      {provider === "google" && (
        // The address on Google's help page: support.google.com/accounts/answer/185839
        <a
          href="https://myaccount.google.com/signinoptions/two-step-verification"
          target="_blank"
          rel="noopener noreferrer"
          className="text-label text-accent underline"
        >
          Open Google's 2-Step Verification settings (new tab)
        </a>
      )}
      <button
        type="button"
        onClick={hide}
        className="cursor-pointer rounded border border-line px-3 py-1.5 text-label"
      >
        Hide for 30 days
      </button>
    </section>
  );
}
