import { type AnyRoute, createMemoryHistory, RouterProvider } from "@tanstack/react-router";
import { render } from "@testing-library/react";

import { createAppRouter } from "../routes";

/** Renders the whole app at an address, optionally with other pages, and returns its router. */
export async function renderAt(address: string, pages?: AnyRoute[]) {
  const router = createAppRouter(createMemoryHistory({ initialEntries: [address] }), pages);
  await router.load();
  render(<RouterProvider router={router} />);
  return router;
}
