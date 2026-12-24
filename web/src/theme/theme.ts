import { useSyncExternalStore } from "react";

export const THEME_CHOICES = ["light", "dark", "system"] as const;
export type ThemeChoice = (typeof THEME_CHOICES)[number];

// public/theme-init.js reads the same key before the app loads.
export const THEME_STORAGE_KEY = "fwh-theme";

let choice: ThemeChoice = "system";
const subscribers = new Set<() => void>();

const osPrefersDark = () => window.matchMedia("(prefers-color-scheme: dark)");

function readSavedChoice(): ThemeChoice {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    return THEME_CHOICES.find((option) => option === saved) ?? "system";
  } catch {
    return "system"; // Storage is blocked, so there is no saved choice.
  }
}

function applyTheme() {
  const system = osPrefersDark().matches ? "dark" : "light";
  document.documentElement.dataset.theme = choice === "system" ? system : choice;
}

function update(next: ThemeChoice) {
  choice = next;
  applyTheme();
  subscribers.forEach((notify) => {
    notify();
  });
}

export function setThemeChoice(next: ThemeChoice) {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, next);
  } catch {
    // Storage is blocked: the choice lasts until the page is closed.
  }
  update(next);
}

/** Loads the saved choice, then follows the OS and other tabs. Returns a function that stops. */
export function initTheme() {
  const os = osPrefersDark();
  const onStorage = (event: StorageEvent) => {
    // The key is null when another tab clears all storage.
    if (event.key === THEME_STORAGE_KEY || event.key === null) update(readSavedChoice());
  };
  update(readSavedChoice());
  os.addEventListener("change", applyTheme);
  window.addEventListener("storage", onStorage);
  return () => {
    os.removeEventListener("change", applyTheme);
    window.removeEventListener("storage", onStorage);
  };
}

function subscribe(notify: () => void) {
  subscribers.add(notify);
  return () => {
    subscribers.delete(notify);
  };
}

export const useThemeChoice = () => useSyncExternalStore(subscribe, () => choice);
