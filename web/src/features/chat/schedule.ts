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
  if (next_at === null) return "En pausa";
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const when = new Intl.DateTimeFormat("es", {
    weekday: "long",
    day: "numeric",
    month: "long",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: zone,
  }).format(next_at * 1000);
  return `Próxima vez: ${when}${zone === local ? "" : ` (${zone})`}`;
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
