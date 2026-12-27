import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import App from "./App";
import { fakeApi, SESSION, signedIn } from "./test/fakeApi";

describe("App", () => {
  it("shows the product name, the global bar and the Overview page", async () => {
    fakeApi({ [SESSION]: signedIn });
    render(<App />);
    expect(await screen.findByRole("heading", { level: 2, name: "Overview" })).toBeInTheDocument();
    // CI's compose-smoke job looks for this heading and this sentence.
    expect(screen.getByRole("heading", { level: 1 }).outerHTML).toMatch(/^<h1[^>]*>finWorkHorse<\/h1>$/);
    expect(screen.getByText(/Nothing to show yet/)).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Theme" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Date range" })).toBeInTheDocument();
  });
});
