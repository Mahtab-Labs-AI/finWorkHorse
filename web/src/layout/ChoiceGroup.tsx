type ChoiceGroupProps<T extends string> = {
  name: string;
  legend: string;
  options: readonly { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
};

/** A labelled row of radio buttons for the global bar. */
export function ChoiceGroup<T extends string>(props: ChoiceGroupProps<T>) {
  return (
    <fieldset className="flex flex-wrap gap-x-stack gap-y-1 rounded-lg border border-line bg-surface px-panel py-2 text-label">
      <legend className="px-1 text-ink-muted">{props.legend}</legend>
      {props.options.map(({ value, label }) => (
        <label key={value} className="flex cursor-pointer items-center gap-1.5">
          <input
            type="radio"
            name={props.name}
            className="accent-accent"
            checked={props.value === value}
            onChange={() => props.onChange(value)}
          />
          {label}
        </label>
      ))}
    </fieldset>
  );
}
