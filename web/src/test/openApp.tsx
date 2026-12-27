import { cleanup, render } from "@testing-library/react";
import { vi } from "vitest";

/** Loads the app as a browser does, with an empty memory. Its router is made from the address. */
export async function openApp(address: string) {
  cleanup();
  window.history.replaceState(null, "", address);
  vi.resetModules();
  const { default: App } = await import("../App");
  render(<App />);
}
