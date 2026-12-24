import { createRoute } from "@tanstack/react-router";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Page } from "./layout/Page";
import { rootRoute } from "./routes";
import { renderAt } from "./test/renderAt";

const SECRET = "token abc123 rejected by broker";
const broken = vi.hoisted(() => ({ page: false, shell: false, renders: 0 }));

vi.mock("./layout/DateRangePicker", () => ({
  DateRangePicker: () => {
    if (broken.shell) throw new Error(SECRET);
    return null;
  },
}));

const getParentRoute = () => rootRoute;
const pages = [
  createRoute({ getParentRoute, path: "/", component: () => <p>Overview works</p> }),
  createRoute({
    getParentRoute,
    path: "/risk",
    component: () => {
      broken.renders += 1;
      if (broken.page) throw new Error(SECRET);
      return <p>Risk works</p>;
    },
  }),
  createRoute({
    getParentRoute,
    path: "/holdings",
    pendingMs: 0,
    loader: () => new Promise<void>(() => undefined),
  }),
];

/** A page that reloads its data when the date range changes, using whatever `load` is at the time. */
const pageWithData = (data: { load: () => Promise<void> }) =>
  createRoute({
    getParentRoute,
    path: "/risk",
    pendingMs: 0,
    pendingMinMs: 0,
    loaderDeps: ({ search }) => ({ range: search.range }),
    loader: () => data.load(),
    component: () => <Page title="Risk">Risk works</Page>,
  });

const expectNoDetails = () => {
  expect(document.body).not.toHaveTextContent("abc123");
};

beforeEach(() => {
  broken.page = false;
  broken.shell = false;
  // React and the router log caught errors; the tests cause them on purpose.
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  return () => {
    vi.restoreAllMocks();
  };
});

describe("page states", () => {
  it("shows a crashed page inside the shell, without the error's details", async () => {
    broken.page = true;
    await renderAt("/risk", pages);
    expect(await screen.findByRole("alert")).toHaveTextContent("This page could not be shown");
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    expect(document.title).toBe("Something went wrong · finWorkHorse");
    expectNoDetails();
  });

  it("recovers with Try again once the cause is gone", async () => {
    broken.page = true;
    await renderAt("/risk", pages);
    const before = broken.renders;
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(broken.renders).toBeGreaterThan(before);
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });

    broken.page = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Risk works")).toBeInTheDocument();
    // The button is gone, so focus must not fall back to the top of the document.
    await waitFor(() => {
      expect(screen.getByRole("main")).toHaveFocus();
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("clears the error when moving to another area", async () => {
    broken.page = true;
    await renderAt("/risk", pages);
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("link", { name: "Overview" }));
    expect(await screen.findByText("Overview works")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the error in place of the shell when the shell crashes", async () => {
    broken.shell = true;
    await renderAt("/", pages);
    expect(await screen.findByRole("alert")).toHaveTextContent("This page could not be shown");
    expectNoDetails();

    broken.shell = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Overview works")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole("main")).toHaveFocus();
    });
  });

  it("shows the loading state while a page waits for its data", async () => {
    await renderAt("/", pages);
    fireEvent.click(screen.getByRole("link", { name: "Holdings" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Loading page…");
    expect(document.title).toBe("Loading · finWorkHorse");
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  });

  it("restores the page's title after its data reloads", async () => {
    const data = { load: () => Promise.resolve() };
    const router = await renderAt("/risk", [pageWithData(data)]);
    expect(document.title).toBe("Risk · finWorkHorse");

    let finish = () => {};
    data.load = () => new Promise((resolve) => (finish = resolve));
    act(() => void router.navigate({ to: "/risk", search: { range: "3m" } }));
    await screen.findByRole("status");
    expect(document.title).toBe("Loading · finWorkHorse");

    finish();
    await waitFor(() => {
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
      expect(document.title).toBe("Risk · finWorkHorse");
    });
  });

  it("leaves focus alone after a slow retry if the user has moved on", async () => {
    const data = { load: (): Promise<void> => Promise.reject(new Error(SECRET)) };
    await renderAt("/risk", [pageWithData(data)]);
    const button = await screen.findByRole("button", { name: "Try again" });

    let finish = () => {};
    data.load = () => new Promise((resolve) => (finish = resolve));
    fireEvent.click(button);
    await screen.findByRole("status");
    const link = screen.getByRole("link", { name: "Overview" });
    link.focus();

    finish();
    await waitFor(() => {
      expect(button).not.toBeInTheDocument();
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
    });
    // Let the crashed page's clean-up run before looking at focus.
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(link).toHaveFocus();
  });
});
