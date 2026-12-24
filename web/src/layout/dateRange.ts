export const DATE_RANGES = [
  { value: "1m", label: "1M" },
  { value: "3m", label: "3M" },
  { value: "ytd", label: "YTD" },
  { value: "1y", label: "1Y" },
  { value: "3y", label: "3Y" },
  { value: "max", label: "Max" },
] as const;
export type DateRange = (typeof DATE_RANGES)[number]["value"];

export const DEFAULT_DATE_RANGE: DateRange = "1y";

/**
 * What the address carries: undefined for the default range or an unknown value.
 * The key is always present, because the router keeps the raw value when it is missing.
 */
export function toRangeSearch(value: unknown): { range?: DateRange } {
  const range = DATE_RANGES.find((option) => option.value === value)?.value;
  return { range: range === DEFAULT_DATE_RANGE ? undefined : range };
}
