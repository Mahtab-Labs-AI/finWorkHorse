import type { ReactNode } from "react";

import { ThemeSwitcher } from "../theme/ThemeSwitcher";
import { Page } from "./Page";

/** A page outside the app, without the menu: there may be nobody signed in. */
export function Standalone({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col">
      <header className="flex flex-wrap items-center gap-panel border-b border-line px-page py-stack">
        <h1 className="mr-auto text-title font-semibold tracking-tight">finWorkHorse</h1>
        <ThemeSwitcher />
      </header>
      <main
        id="page"
        tabIndex={-1}
        className="mx-auto flex w-full max-w-xl flex-col gap-stack p-page outline-none"
      >
        <Page title={title}>{children}</Page>
      </main>
    </div>
  );
}
