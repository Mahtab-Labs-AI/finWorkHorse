import { useLocation, useNavigate, useSearch } from "@tanstack/react-router";

import { ChoiceGroup } from "./ChoiceGroup";
import { DATE_RANGES, DEFAULT_DATE_RANGE, toRangeSearch } from "./dateRange";

/** Keeps the chosen range in the address, so links, reloads and Back all respect it. */
export function DateRangePicker() {
  const { range = DEFAULT_DATE_RANGE } = useSearch({ from: "__root__" });
  // The full path, because "." means the nearest known page on an unknown address.
  const to = useLocation({ select: (location) => location.pathname });
  const navigate = useNavigate();
  return (
    <ChoiceGroup
      name="range"
      legend="Date range"
      options={DATE_RANGES}
      value={range}
      onChange={(next) => void navigate({ to, search: toRangeSearch(next), resetScroll: false })}
    />
  );
}
