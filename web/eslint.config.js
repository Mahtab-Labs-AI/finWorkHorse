import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

// Only the client compares an answer's session with the page's (#277).
const message = "Send requests through web/src/api/client.ts, which refuses another person's answer.";
const senders = ["fetch", "XMLHttpRequest", "EventSource", "WebSocket", "sendBeacon"];
const named = `:matches(Identifier[name=/^(${senders.join("|")})$/], Literal[value=/^(${senders.join("|")})$/])`;

export default tseslint.config(
  { ignores: ["dist", "node_modules"] },
  {
    files: ["**/*.{ts,tsx}"],
    extends: [js.configs.recommended, ...tseslint.configs.strict],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      "react-hooks": reactHooks,
      "react-refresh": reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
    },
  },
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/api/client.ts", "src/test/**", "**/*.test.{ts,tsx}"],
    rules: {
      "no-restricted-globals": ["error", ...senders.map((name) => ({ name, message }))],
      "no-restricted-imports": ["error", { name: "openapi-fetch", message }],
      "no-restricted-syntax": [
        "error",
        { selector: `MemberExpression > ${named}.property`, message },
        { selector: `Property > ${named}.key`, message },
        { selector: 'ImportExpression > Literal[value="openapi-fetch"]', message },
      ],
    },
  },
);
