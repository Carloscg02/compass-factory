import type { ReactNode } from "react";
import { SelectField, TextField } from "@/ui/Field";
import { DAY_OPTIONS, newRepeat, repeatLabel } from "./schedule";
import type { ChatRepeat } from "./types";

const EVERY = [
  { value: "", label: "No se repite" },
  { value: "hour", label: "Cada hora" },
  { value: "day", label: "Cada día" },
  { value: "weekdays", label: "De lunes a viernes" },
  { value: "week", label: "Cada semana" },
];

/** Whether a thread asks the same again by itself, and when. */
export function RepeatField({
  repeat,
  onChange,
  disabled,
  hint,
}: {
  repeat: ChatRepeat | null;
  onChange: (repeat: ChatRepeat | null) => void;
  disabled?: boolean;
  hint?: ReactNode;
}) {
  function choose(every: string) {
    if (!every) return onChange(null);
    const next = newRepeat(every as ChatRepeat["every"]);
    // The hour that was chosen stays, unless it goes to or from the minutes of each hour.
    const same = repeat && (repeat.every === "hour") === (every === "hour");
    onChange(same ? { ...repeat, every: next.every } : next);
  }
  return (
    <div className="flex flex-col gap-2">
      <SelectField
        label="Repetir"
        value={repeat?.every ?? ""}
        onChange={(event) => choose(event.target.value)}
        options={EVERY}
        disabled={disabled}
      />
      {repeat && repeat.every !== "hour" && (
        <div className="flex gap-3">
          {repeat.every === "week" && (
            <SelectField
              label="Día"
              className="flex-1"
              value={String(repeat.day)}
              onChange={(event) => onChange({ ...repeat, day: Number(event.target.value) })}
              options={DAY_OPTIONS}
              disabled={disabled}
            />
          )}
          <TextField
            label="Hora"
            type="time"
            required
            className="flex-1"
            value={repeat.at}
            onChange={(event) => onChange({ ...repeat, at: event.target.value })}
            disabled={disabled}
          />
        </div>
      )}
      {repeat && (
        <p className="text-dense text-text-secondary lg:text-meta">
          {repeat.at && `${repeatLabel(repeat)}. `}
          {hint}
        </p>
      )}
    </div>
  );
}
