/// <reference types="node" />
import { readFileSync } from "node:fs";

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ThemeSwitcher } from "./ThemeSwitcher";
import { initTheme, THEME_STORAGE_KEY } from "./theme";

const initScript = readFileSync("public/theme-init.js", "utf8");

let osDark = false;
let osListeners = new Set<() => void>();
let stop: (() => void) | undefined;

function setOsDark(dark: boolean) {
  osDark = dark;
  act(() => {
    osListeners.forEach((listener) => {
      listener();
    });
  });
}

function start() {
  stop = initTheme();
  render(<ThemeSwitcher />);
}

const applied = () => document.documentElement.dataset.theme;
const radio = (name: string) => screen.getByRole("radio", { name });

beforeEach(() => {
  osDark = false;
  osListeners = new Set();
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  vi.stubGlobal("matchMedia", () => ({
    get matches() {
      return osDark;
    },
    addEventListener: (_: string, listener: () => void) => osListeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => osListeners.delete(listener),
  }));
});

afterEach(() => {
  stop?.();
  stop = undefined;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("ThemeSwitcher", () => {
  it("defaults to the system theme and saves nothing", () => {
    osDark = true;
    start();
    expect(screen.getByRole("group", { name: "Theme" })).toBeInTheDocument();
    expect(radio("System")).toBeChecked();
    expect(applied()).toBe("dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
  });

  it("follows OS changes while set to system", () => {
    start();
    expect(applied()).toBe("light");
    setOsDark(true);
    expect(applied()).toBe("dark");
    setOsDark(false);
    expect(applied()).toBe("light");
  });

  it("applies, saves and restores an explicit choice, and ignores the OS", () => {
    start();
    fireEvent.click(radio("Dark"));
    expect(radio("Dark")).toBeChecked();
    expect(applied()).toBe("dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    stop?.();
    delete document.documentElement.dataset.theme;
    act(() => {
      stop = initTheme();
    });
    expect(radio("Dark")).toBeChecked();
    setOsDark(true);
    setOsDark(false);
    expect(applied()).toBe("dark");
  });

  it("follows the OS again after switching back to system", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    osDark = true;
    start();
    expect(applied()).toBe("light");
    fireEvent.click(radio("System"));
    expect(applied()).toBe("dark");
  });

  it("follows a choice made in another tab", () => {
    start();
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY }));
    });
    expect(radio("Dark")).toBeChecked();
    expect(applied()).toBe("dark");
  });

  it("treats an unknown saved value as system", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "sepia");
    start();
    expect(radio("System")).toBeChecked();
    expect(applied()).toBe("light");
  });

  it("still switches when storage is blocked", () => {
    const blocked = () => {
      throw new DOMException("blocked", "SecurityError");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    start();
    expect(radio("System")).toBeChecked();
    fireEvent.click(radio("Dark"));
    expect(applied()).toBe("dark");
  });
});

describe("theme-init.js", () => {
  it.each([null, "light", "dark", "system", "sepia"])("agrees with the store for %s", (saved) => {
    if (saved) localStorage.setItem(THEME_STORAGE_KEY, saved);
    for (const dark of [false, true]) {
      osDark = dark;
      new Function(initScript)();
      const early = applied();
      initTheme()();
      expect(["light", "dark"]).toContain(early);
      expect(early).toBe(applied());
    }
  });
});
