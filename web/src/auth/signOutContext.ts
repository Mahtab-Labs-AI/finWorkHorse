import { createContext } from "react";

/** Hides the app and signs out. SessionGate provides it, because it decides what is shown. */
export const SignOutContext = createContext<() => void>(() => undefined);
