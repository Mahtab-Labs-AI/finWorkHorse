import { setThemeChoice, THEME_CHOICES, useThemeChoice } from "./theme";

const LABELS = { light: "Light", dark: "Dark", system: "System" };

export function ThemeSwitcher() {
  const choice = useThemeChoice();
  return (
    <fieldset className="flex gap-stack rounded-lg border border-line bg-surface px-panel py-2 text-label">
      <legend className="px-1 text-ink-muted">Theme</legend>
      {THEME_CHOICES.map((option) => (
        <label key={option} className="flex cursor-pointer items-center gap-1.5">
          <input
            type="radio"
            name="theme"
            className="accent-accent"
            checked={choice === option}
            onChange={() => {
              setThemeChoice(option);
            }}
          />
          {LABELS[option]}
        </label>
      ))}
    </fieldset>
  );
}
