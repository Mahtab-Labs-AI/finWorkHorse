import {
  createRootRoute, createRoute, createRouter, Link, retainSearchParams, type RouterHistory,
} from "@tanstack/react-router";

import { AppShell } from "./layout/AppShell";
import { AREAS } from "./layout/areas";
import { toRangeSearch } from "./layout/dateRange";
import { Page } from "./layout/Page";

const rootRoute = createRootRoute({
  validateSearch: (search: Record<string, unknown>) => toRangeSearch(search.range),
  // Links between areas keep the date range.
  search: { middlewares: [retainSearchParams(["range"])] },
  component: AppShell,
  notFoundComponent: () => (
    <Page title="Page not found">
      <p>
        There is no page at this address.{" "}
        <Link to="/" className="text-accent underline">
          Go to Overview
        </Link>
      </p>
    </Page>
  ),
});

const areaRoutes = AREAS.map(({ path, label }) =>
  createRoute({
    getParentRoute: () => rootRoute,
    path,
    component: () => (
      <Page title={label}>
        <p className="text-ink-muted">Nothing to show yet. This page arrives in a later sprint.</p>
      </Page>
    ),
  }),
);

export function createAppRouter(history?: RouterHistory) {
  const routeTree = rootRoute.addChildren(areaRoutes);
  return createRouter({ routeTree, history, scrollRestoration: true });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
