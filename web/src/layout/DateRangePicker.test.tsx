import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderAt } from "../test/renderAt";

const group = () => within(screen.getByRole("group", { name: "Date range" }));
const radio = (name: string) => group().getByRole("radio", { name });

async function expectChosen(name: string) {
  await waitFor(() => {
    expect(radio(name)).toBeChecked();
  });
}

describe("DateRangePicker", () => {
  it("offers the presets and defaults to 1Y with a clean address", async () => {
    const router = await renderAt("/");
    const radios = group().getAllByRole("radio");
    expect(radios.map((input) => input.closest("label")?.textContent)).toEqual(["1M", "3M", "YTD", "1Y", "3Y", "Max"]);
    expect(radio("1Y")).toBeChecked();
    expect(router.state.location.href).toBe("/");
  });

  it("keeps the choice in the address, across areas, until the default is chosen", async () => {
    const router = await renderAt("/");
    fireEvent.click(radio("3M"));
    await expectChosen("3M");
    expect(router.state.location.href).toBe("/?range=3m");

    fireEvent.click(screen.getByRole("link", { name: "Risk" }));
    await screen.findByRole("heading", { level: 2, name: "Risk" });
    expect(radio("3M")).toBeChecked();
    expect(router.state.location.href).toBe("/risk?range=3m");

    fireEvent.click(radio("1Y"));
    await expectChosen("1Y");
    expect(router.state.location.href).toBe("/risk");
  });

  it("restores the choice from the address", async () => {
    await renderAt("/allocation?range=max");
    expect(radio("Max")).toBeChecked();
  });

  it.each(["?range=2w", "?range=", "?range=5", "?range=3m&range=1m"])(
    "falls back to 1Y for %s",
    async (search) => {
      await renderAt(`/${search}`);
      expect(radio("1Y")).toBeChecked();
    },
  );

  it("goes back to the previous choice with Back", async () => {
    const router = await renderAt("/?range=ytd");
    fireEvent.click(radio("3Y"));
    await expectChosen("3Y");
    act(() => {
      router.history.back();
    });
    await expectChosen("YTD");
  });
});
