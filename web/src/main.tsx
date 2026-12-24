import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import "./index.css";
import { initTheme } from "./theme/theme";

const root = document.getElementById("root");
if (!root) {
  throw new Error("Missing #root element in index.html");
}

initTheme();

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
