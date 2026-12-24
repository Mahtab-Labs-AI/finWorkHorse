import { ChoiceGroup } from "../layout/ChoiceGroup";
import { setThemeChoice, useThemeChoice } from "./theme";

const OPTIONS = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "system", label: "System" },
] as const;

export function ThemeSwitcher() {
  return (
    <ChoiceGroup
      name="theme"
      legend="Theme"
      options={OPTIONS}
      value={useThemeChoice()}
      onChange={setThemeChoice}
    />
  );
}
