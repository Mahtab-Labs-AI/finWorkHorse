import { RouterProvider } from "@tanstack/react-router";

import { SessionGate } from "./auth/SessionGate";
import { createAppRouter } from "./routes";

const router = createAppRouter();

export default function App() {
  return (
    <SessionGate>
      <RouterProvider router={router} />
    </SessionGate>
  );
}
