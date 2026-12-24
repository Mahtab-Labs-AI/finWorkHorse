/** The eight areas of the app, in menu order (docs/ux.md). The menu and the routes both use this list. */
export const AREAS = [
  { path: "/", label: "Overview" },
  { path: "/holdings", label: "Holdings" },
  { path: "/allocation", label: "Allocation" },
  { path: "/performance", label: "Performance" },
  { path: "/risk", label: "Risk" },
  { path: "/transactions", label: "Transactions" },
  { path: "/imports", label: "Imports" },
  { path: "/settings", label: "Settings" },
] as const;
