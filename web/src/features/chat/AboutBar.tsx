import { Link } from "react-router";
import type { BacklogItem } from "@/api/types";
import { backlogStatusLabel, backlogTone } from "@/features/backlog/backlogStatus";
import { SignalGlyph } from "@/ui/Status";

const ROW = "flex min-h-touch min-w-0 shrink-0 items-center gap-2 border-b border-border-subtle px-4 text-dense lg:min-h-10 lg:px-6 lg:text-meta";

/** The backlog item a thread is about. `item` is null when it no longer exists. */
export function AboutBar({ title, item }: { title: string; item: BacklogItem | null | undefined }) {
  if (item === null) {
    return (
      <p className={ROW}>
        <span className="truncate text-text-muted">«{title}» ya no existe en el backlog.</span>
      </p>
    );
  }
  if (!item) {
    return (
      <p className={ROW}>
        <span className="truncate text-text-secondary">{title}</span>
      </p>
    );
  }
  return (
    <Link
      to={`/backlog/${encodeURIComponent(item.item_id)}`}
      className={`${ROW} transition-colors duration-150 ease-kb hover:bg-surface-subtle active:opacity-70`}
    >
      <SignalGlyph tone={backlogTone(item.status, item.task_status)} />
      <span className="min-w-0 truncate font-medium text-text-primary">{item.title}</span>
      <span className="ml-auto shrink-0 font-mono text-meta text-text-muted">
        {item.priority} · {backlogStatusLabel(item.status)}
      </span>
    </Link>
  );
}
