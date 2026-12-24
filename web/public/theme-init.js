// Sets the theme before first paint so a saved choice doesn't flash. Keep in step with src/theme/theme.ts.
(function () {
  var saved = null;
  try {
    saved = localStorage.getItem("fwh-theme");
  } catch {
    // Storage is blocked: follow the system.
  }
  var osDark = matchMedia("(prefers-color-scheme: dark)").matches;
  var dark = saved === "dark" || (saved !== "light" && osDark);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
})();
