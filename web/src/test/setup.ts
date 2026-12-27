import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

// jsdom has no layout, and the router scrolls after navigation.
window.scrollTo = vi.fn();

// Set here, before any test imports the API client, which keeps the fetch it finds first.
globalThis.fetch = vi.fn();

beforeEach(() => {
  vi.mocked(fetch)
    .mockReset()
    .mockImplementation(() => Promise.reject(new Error("This test expects no request")));
});

afterEach(() => {
  cleanup();
});
