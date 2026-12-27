import { Link, Outlet, useLocation } from "@tanstack/react-router";
import { useContext, useEffect, useRef } from "react";

import { SecondStepBanner } from "../auth/SecondStepBanner";
import { SignOutContext } from "../auth/signOutContext";
import { ThemeSwitcher } from "../theme/ThemeSwitcher";
import { AREAS } from "./areas";
import { DateRangePicker } from "./DateRangePicker";

export function AppShell() {
  const signOut = useContext(SignOutContext);
  // Without a trailing slash, so /risk/ and /risk count as the same page.
  const pathname = useLocation({ select: (location) => location.pathname.replace(/\/+$/, "") });
  const shownPath = useRef(pathname);
  const main = useRef<HTMLElement>(null);
  const nav = useRef<HTMLElement>(null);

  // Show the current item when the menu scrolls sideways, without moving the window. Then move
  // keyboard and screen-reader users to the new page, but not on first load or a filter change.
  useEffect(() => {
    const current = nav.current?.querySelector<HTMLElement>("[aria-current=page]");
    if (nav.current && current) nav.current.scrollLeft = current.offsetLeft;
    if (shownPath.current === pathname) return;
    shownPath.current = pathname;
    main.current?.focus({ preventScroll: true });
  }, [pathname]);

  return (
    <div className="flex min-h-screen flex-col">
      <a href="#page" className="sr-only focus:not-sr-only focus:fixed focus:bg-surface focus:p-2">
        Skip to page
      </a>
      <header className="flex flex-wrap items-center gap-panel border-b border-line px-page py-stack">
        <h1 className="mr-auto text-title font-semibold tracking-tight">finWorkHorse</h1>
        <DateRangePicker />
        <ThemeSwitcher />
        <button
          type="button"
          onClick={signOut}
          className="cursor-pointer rounded border border-line bg-surface px-3 py-1.5 text-label"
        >
          Sign out
        </button>
      </header>
      <SecondStepBanner />
      <div className="flex flex-1 flex-col md:flex-row">
        <nav
          ref={nav}
          aria-label="Main"
          className="relative flex overflow-x-auto border-b border-line p-2 md:w-48 md:flex-col md:border-r md:border-b-0"
        >
          {AREAS.map(({ path, label }) => (
            <Link
              key={path}
              to={path}
              activeOptions={{ exact: path === "/", includeSearch: false }}
              className="border-b-2 border-transparent px-stack py-2 text-ink-muted hover:text-ink aria-[current=page]:border-accent aria-[current=page]:font-semibold aria-[current=page]:text-ink md:border-b-0 md:border-l-2"
            >
              {label}
            </Link>
          ))}
        </nav>
        <main
          ref={main}
          id="page"
          tabIndex={-1}
          className="flex min-w-0 flex-1 flex-col gap-stack p-page outline-none"
        >
          <Outlet />
        </main>
      </div>
    </div>
  );
}
