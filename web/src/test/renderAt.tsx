import { createMemoryHistory, RouterProvider } from "@tanstack/react-router";
import { render } from "@testing-library/react";

import { createAppRouter } from "../routes";

/** Renders the whole app at an address, and returns its router. */
export async function renderAt(address: string) {
  const router = createAppRouter(createMemoryHistory({ initialEntries: [address] }));
  await router.load();
  render(<RouterProvider router={router} />);
  return router;
}
