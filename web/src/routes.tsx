import {
  createRootRoute, createRoute, createRouter, Link, retainSearchParams,
  type RouterHistory,
} from "@tanstack/react-router";

import { EmptyState, LoadingState } from "./components/states";
import { AppShell } from "./layout/AppShell";
import { AREAS } from "./layout/areas";
import { toRangeSearch } from "./layout/dateRange";
import { Page } from "./layout/Page";
import { PageError } from "./layout/PageError";

export const rootRoute = createRootRoute({
  validateSearch: (search: Record<string, unknown>) => toRangeSearch(search.range),
  // Links between areas keep the date range.
  search: { middlewares: [retainSearchParams(["range"])] },
  component: AppShell,
  // The shell itself crashed, so there is no menu or page area around this.
  errorComponent: () => (
    <main id="page" tabIndex={-1} className="flex flex-col gap-stack p-page outline-none">
      <PageError />
    </main>
  ),
  notFoundComponent: () => (
    <Page title="Page not found">
      <EmptyState
        title="There is no page at this address"
        action={
          <Link to="/" className="text-accent underline">
            Go to Overview
          </Link>
        }
      >
        The link may be old or mistyped.
      </EmptyState>
    </Page>
  ),
});

const areaRoutes = AREAS.map(({ path, label }) =>
  createRoute({
    getParentRoute: () => rootRoute,
    path,
    component: () => (
      <Page title={label}>
        <EmptyState title="Nothing to show yet">This page arrives in a later sprint.</EmptyState>
      </Page>
    ),
  }),
);

export type AreaRoutes = typeof areaRoutes;

/** Tests pass other pages. The type stays exact, so a link to an unknown page fails the type check. */
export function createAppRouter(history?: RouterHistory, pages: AreaRoutes = areaRoutes) {
  const routeTree = rootRoute.addChildren(pages);
  return createRouter({
    routeTree,
    history,
    scrollRestoration: true,
    defaultErrorComponent: PageError,
    defaultPendingComponent: () => (
      <Page title="Loading">
        <LoadingState label="Loading page…" />
      </Page>
    ),
  });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
