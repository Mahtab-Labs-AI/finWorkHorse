import { type AnyRoute, createMemoryHistory, RouterProvider } from "@tanstack/react-router";
import { render } from "@testing-library/react";

import { type AreaRoutes, createAppRouter } from "../routes";

/** Renders the whole app at an address, optionally with other pages, and returns its router. */
export async function renderAt(address: string, pages?: AnyRoute[]) {
  const history = createMemoryHistory({ initialEntries: [address] });
  const router = createAppRouter(history, pages as unknown as AreaRoutes | undefined);
  await router.load();
  render(<RouterProvider router={router} />);
  return router;
}
