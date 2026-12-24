import type { ReactNode } from "react";

const PANEL = "flex flex-col items-start gap-stack rounded-lg border border-line bg-surface p-panel";

type EmptyStateProps = { title: string; children: ReactNode; action?: ReactNode };

/** Nothing to show, and what the user can do about it. */
export function EmptyState({ title, children, action }: EmptyStateProps) {
  return (
    <div className={PANEL}>
      <p className="font-semibold">{title}</p>
      <p className="text-ink-muted">{children}</p>
      {action}
    </div>
  );
}

/** A labelled wait, with placeholder bars that stay still when the user prefers reduced motion. */
export function LoadingState({ label }: { label: string }) {
  return (
    <div role="status" className={PANEL}>
      <p className="text-ink-muted">{label}</p>
      <div aria-hidden="true" className="flex w-full flex-col gap-2 motion-safe:animate-pulse">
        <div className="h-4 w-2/3 rounded bg-line" />
        <div className="h-4 w-1/2 rounded bg-line" />
      </div>
    </div>
  );
}

type ErrorStateProps = { title: string; children: ReactNode; onRetry?: () => void };

/** Something failed. Pass written text, never an error's message: it can hold tokens or server details. */
export function ErrorState({ title, children, onRetry }: ErrorStateProps) {
  return (
    <div role="alert" className={`${PANEL} border-l-4 border-l-ink`}>
      <p className="font-semibold">{title}</p>
      <p className="text-ink-muted">{children}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="cursor-pointer rounded bg-accent px-3 py-1.5 text-label text-accent-ink"
        >
          Try again
        </button>
      )}
    </div>
  );
}
