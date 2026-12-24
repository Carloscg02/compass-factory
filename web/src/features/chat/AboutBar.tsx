import { Link } from "react-router";
import type { BacklogItem, TaskRecord } from "@/api/types";
import { labelForStatus, toneForStatus, type SignalTone } from "@/domain/status";
import { backlogStatusLabel, backlogTone } from "@/features/backlog/backlogStatus";
import { SignalGlyph } from "@/ui/Status";

const ROW = "flex min-h-touch min-w-0 shrink-0 items-center gap-2 border-b border-border-subtle px-4 text-dense lg:min-h-10 lg:px-6 lg:text-meta";

interface Subject {
  to: string;
  title: string;
  tone: SignalTone;
  state: string;
}

export const aboutItem = (item: BacklogItem): Subject => ({
  to: `/backlog/${encodeURIComponent(item.item_id)}`,
  title: item.title,
  tone: backlogTone(item.status, item.task_status),
  state: `${item.priority} · ${backlogStatusLabel(item.status)}`,
});

export const aboutTask = (task: TaskRecord): Subject => ({
  to: `/tasks/${encodeURIComponent(task.task_id)}`,
  title: task.title,
  tone: toneForStatus(task.status),
  state: labelForStatus(task.status),
});

/** What a thread is about. `now` is null when it no longer exists, and undefined until known. */
export function AboutBar({ title, now }: { title: string; now: Subject | null | undefined }) {
  if (!now) {
    return (
      <p className={ROW}>
        <span className={now === null ? "truncate text-text-muted" : "truncate text-text-secondary"}>
          {now === null ? `«${title}» ya no existe en kband.` : title}
        </span>
      </p>
    );
  }
  return (
    <Link
      to={now.to}
      className={`${ROW} transition-colors duration-150 ease-kb hover:bg-surface-subtle active:opacity-70`}
    >
      <SignalGlyph tone={now.tone} />
      <span className="min-w-0 truncate font-medium text-text-primary">{now.title}</span>
      <span className="ml-auto shrink-0 font-mono text-meta text-text-muted">{now.state}</span>
    </Link>
  );
}
