import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EmptyState, ErrorState, LoadingState } from "./states";

describe("EmptyState", () => {
  it("shows its text and action without announcing anything", () => {
    render(
      <EmptyState title="No transactions yet" action={<a href="/imports">Import a file</a>}>
        Import a broker file to see them here.
      </EmptyState>,
    );
    expect(screen.getByText("No transactions yet")).toBeInTheDocument();
    expect(screen.getByText("Import a broker file to see them here.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Import a file" })).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("LoadingState", () => {
  it("announces its label and hides the placeholder bars from screen readers", () => {
    render(<LoadingState label="Loading holdings…" />);
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent(/^Loading holdings…$/);
    expect(status.querySelector("[aria-hidden=true]")).toBeInTheDocument();
  });
});

describe("ErrorState", () => {
  it("announces its text and offers a retry", () => {
    const retry = vi.fn();
    render(
      <ErrorState title="Holdings could not be loaded" onRetry={retry}>
        Your data is safe.
      </ErrorState>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Holdings could not be loaded");
    expect(screen.getByRole("alert")).toHaveTextContent("Your data is safe.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it("has no button when there is nothing to retry", () => {
    render(<ErrorState title="Holdings could not be loaded">Your data is safe.</ErrorState>);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
