import { DatePicker } from "./DatePicker";
import { TimePicker } from "./TimePicker";
import { FIELD_LABEL } from "./fieldStyles";

/** Date + time as one field, on the shared pickers. Same value as a native
 *  datetime-local input ("YYYY-MM-DDTHH:MM", or "" for none). */
export function DateTimeField({
  label,
  value,
  onChange,
  defaultTime = "00:00",
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** Time filled in when a date is picked first. */
  defaultTime?: string;
}) {
  const [date = "", time = ""] = value.split("T");
  return (
    <div role="group" aria-label={label}>
      <span className={FIELD_LABEL}>{label}</span>
      <div className="grid grid-cols-[minmax(0,1fr)_8.5rem] gap-2">
        <DatePicker value={date} onChange={(d) => onChange(d ? `${d}T${time.slice(0, 5) || defaultTime}` : "")} />
        <TimePicker required disabled={!date} placeholder="Time" value={time.slice(0, 5)} onChange={(t) => onChange(`${date}T${t || defaultTime}`)} />
      </div>
    </div>
  );
}
