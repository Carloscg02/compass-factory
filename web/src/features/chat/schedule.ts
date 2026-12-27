import type { ChatRepeat, ChatSchedule } from "./types";

const DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];

export const DAY_OPTIONS = DAYS.map((name, day) => ({
  value: String(day),
  label: name[0].toUpperCase() + name.slice(1),
}));

/** When it repeats, in words. */
export function repeatLabel({ every, at, day }: Pick<ChatRepeat, "every" | "at" | "day">): string {
  if (every === "hour") return `Cada hora, en el minuto ${at.slice(3)}`;
  if (every === "weekdays") return `De lunes a viernes, ${at}`;
  return every === "week" ? `Cada ${DAYS[day]}, ${at}` : `Cada día, ${at}`;
}

/** The next time, by the clock of the task: it may have been made somewhere else. */
export function nextLabel({ next_at, zone }: Pick<ChatSchedule, "next_at" | "zone">): string {
  return next_at === null ? "En pausa" : `Próxima vez: ${clock(next_at, zone)}`;
}

/** What a new one will do. With its date: it is read again days after. */
export function arrangedLabel(rule?: Omit<ChatSchedule, "text" | "paused"> | null): string {
  if (!rule) return "Esta tarea ya no se repite.";
  const label = repeatLabel(rule);
  const first = rule.next_at === null ? "Está en pausa" : `La primera vez, el ${clock(rule.next_at, rule.zone)}`;
  return `Programada: ${label[0].toLowerCase()}${label.slice(1)}. ${first}.`;
}

function clock(seconds: number, zone: string): string {
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const when = new Intl.DateTimeFormat("es", {
    weekday: "long",
    day: "numeric",
    month: "long",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: zone,
  }).format(seconds * 1000);
  return `${when}${zone === local ? "" : ` (${zone})`}`;
}

/** What a new one starts with: this hour, or this minute, where the person is. */
export function newRepeat(every: ChatRepeat["every"]): ChatRepeat {
  const now = new Date();
  const two = (part: number) => String(part).padStart(2, "0");
  return {
    every,
    at: every === "hour" ? `${two(now.getHours())}:${two(now.getMinutes())}` : "07:00",
    day: (now.getDay() + 6) % 7,
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  };
}
