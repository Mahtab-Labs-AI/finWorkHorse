import { Link } from "@tanstack/react-router";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AREAS } from "./layout/areas";
import { renderAt } from "./test/renderAt";

const menu = () => within(screen.getByRole("navigation", { name: "Main" }));
const currentItems = () =>
  menu()
    .getAllByRole("link")
    .filter((link) => link.getAttribute("aria-current") === "page")
    .map((link) => link.textContent);

// @ts-expect-error Checked by tsc, not run: a link to an unknown page must be a type error.
export const brokenLink = () => <Link to="/no-such-page" />;

describe("navigation", () => {
  it("lists the eight areas in order", async () => {
    await renderAt("/");
    const labels = "Overview Holdings Allocation Performance Risk Transactions Imports Settings";
    expect(menu().getAllByRole("link").map((link) => link.textContent)).toEqual(labels.split(" "));
  });

  it.each(AREAS)("shows $label at $path as the only current item", async ({ path, label }) => {
    await renderAt(path);
    expect(screen.getByRole("heading", { level: 2, name: label })).toBeInTheDocument();
    expect(currentItems()).toEqual([label]);
    expect(document.title).toBe(`${label} · finWorkHorse`);
  });

  it("changes page, title and focus when a menu item is clicked", async () => {
    await renderAt("/");
    expect(screen.getByRole("main")).not.toHaveFocus();
    fireEvent.click(menu().getByRole("link", { name: "Risk" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Risk" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole("main")).toHaveFocus();
    });
    expect(currentItems()).toEqual(["Risk"]);
    expect(document.title).toBe("Risk · finWorkHorse");
  });

  it("keeps the menu on an unknown address and links back to Overview", async () => {
    await renderAt("/nowhere");
    expect(screen.getByRole("heading", { level: 2, name: "Page not found" })).toBeInTheDocument();
    expect(document.title).toBe("Page not found · finWorkHorse");
    expect(currentItems()).toEqual([]);
    fireEvent.click(screen.getByRole("link", { name: "Go to Overview" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Overview" })).toBeInTheDocument();
  });

  it("scrolls only the menu to show the current item on a narrow screen", async () => {
    vi.spyOn(HTMLElement.prototype, "offsetLeft", "get").mockReturnValue(600);
    await renderAt("/settings");
    expect(screen.getByRole("navigation").scrollLeft).toBe(600);
    vi.restoreAllMocks();
  });

  it("offers a skip link to the page area", async () => {
    await renderAt("/");
    const skip = screen.getByRole("link", { name: "Skip to page" });
    expect(skip).toHaveAttribute("href", `#${screen.getByRole("main").id}`);
  });
});
