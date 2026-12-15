import { Fragment } from "react";
import type { BacklogItem } from "@/api/types";
import { labelForStatus } from "@/domain/status";
import { MetaSep, RowLink, RowList, Section } from "@/ui/Layout";
import { SignalGlyph } from "@/ui/Status";
import { cn } from "@/ui/cn";
import {
  backlogKindLabel,
  backlogStatusLabel,
  backlogTone,
  priorityClass,
} from "./backlogStatus";

export type BacklogStatusFilter = "all" | "open" | "in_progress" | "done";

export function matchesStatusFilter(item: BacklogItem, filter: BacklogStatusFilter): boolean {
  switch (filter) {
    case "open":
      return item.status === "OPEN";
    case "in_progress":
      return item.status === "IN_DISCOVERY" || item.status === "QUEUED";
    case "done":
      return item.status === "DONE";
    case "all":
    default:
      return item.status !== "ARCHIVED";
  }
}

function BacklogItemRow({
  item,
  activeItemId,
  indented = false,
  trailing,
}: {
  item: BacklogItem;
  activeItemId?: string;
  indented?: boolean;
  trailing?: React.ReactNode;
}) {
  const isActive = item.item_id === activeItemId;
  const tone = backlogTone(item.status, item.task_status);
  const isRunning = item.status === "IN_DISCOVERY" || item.task_status === "RUNNING";

  return (
    <li className="min-w-0">
      <RowLink
        to={`/backlog/${encodeURIComponent(item.item_id)}`}
        aria-current={isActive ? "true" : undefined}
        className={cn(
          isActive && "bg-surface-subtle",
          indented && "pl-8 lg:pl-10",
        )}
        leading={<SignalGlyph tone={tone} active={isRunning} />}
        title={item.title}
        meta={
          <>
            <span className={cn("font-mono uppercase", priorityClass(item.priority))}>
              {item.priority}
            </span>
            <MetaSep />
            <span className="font-mono uppercase">{backlogKindLabel(item.kind)}</span>
            <MetaSep />
            <span>{item.repo_alias}</span>
            <MetaSep />
            <span className="font-mono uppercase">{backlogStatusLabel(item.status)}</span>
            {item.task_status === "FAILED" && (
              <>
                <MetaSep />
                <span className="font-mono uppercase text-signal-fail">
                  Tarea: {labelForStatus(item.task_status)}
                </span>
              </>
            )}
          </>
        }
        trailing={trailing}
      />
    </li>
  );
}

export function BacklogList({
  items,
  allItems,
  activeItemId,
  statusFilter,
}: {
  items: BacklogItem[];
  allItems: BacklogItem[];
  activeItemId?: string;
  statusFilter: BacklogStatusFilter;
}) {
  const childrenByParent = new Map<string, BacklogItem[]>();
  for (const item of allItems) {
    if (item.parent_id) {
      const list = childrenByParent.get(item.parent_id) ?? [];
      list.push(item);
      childrenByParent.set(item.parent_id, list);
    }
  }
  for (const list of childrenByParent.values()) {
    list.sort((a, b) => a.position - b.position);
  }

  const phases = items.filter((item) => item.kind === "phase");
  const shownIds = new Set<string>();

  const phaseGroups = phases
    .map((phase) => {
      const allChildren = childrenByParent.get(phase.item_id) ?? [];
      const visibleChildren = allChildren.filter((child) =>
        matchesStatusFilter(child, statusFilter),
      );
      const phaseMatches = matchesStatusFilter(phase, statusFilter);
      if (!phaseMatches && visibleChildren.length === 0) {
        return null;
      }
      shownIds.add(phase.item_id);
      for (const child of visibleChildren) {
        shownIds.add(child.item_id);
      }
      const doneCount = allChildren.filter((c) => c.status === "DONE").length;
      return {
        phase,
        visibleChildren,
        doneCount,
        totalCount: allChildren.length,
      };
    })
    .filter((g): g is NonNullable<typeof g> => g !== null);

  // Include phases whose children matched the status filter even if the phase itself had another status
  if (statusFilter !== "all") {
    for (const phase of allItems) {
      if (phase.kind !== "phase" || shownIds.has(phase.item_id)) continue;
      const allChildren = childrenByParent.get(phase.item_id) ?? [];
      const visibleChildren = allChildren.filter((child) =>
        matchesStatusFilter(child, statusFilter),
      );
      if (visibleChildren.length > 0) {
        shownIds.add(phase.item_id);
        for (const child of visibleChildren) {
          shownIds.add(child.item_id);
        }
        const doneCount = allChildren.filter((c) => c.status === "DONE").length;
        phaseGroups.push({
          phase,
          visibleChildren,
          doneCount,
          totalCount: allChildren.length,
        });
      }
    }
  }

  const standaloneFeatures = items.filter(
    (item) =>
      item.kind === "feature" &&
      !shownIds.has(item.item_id) &&
      matchesStatusFilter(item, statusFilter),
  );

  return (
    <div className="min-w-0">
      {phaseGroups.length > 0 && (
        <Section id="backlog-phases" title="Fases" count={phaseGroups.length}>
          <RowList label="Fases de backlog">
            {phaseGroups.map(({ phase, visibleChildren, doneCount, totalCount }) => (
              <Fragment key={phase.item_id}>
                <BacklogItemRow
                  item={phase}
                  activeItemId={activeItemId}
                  trailing={
                    <span className="num font-mono text-meta text-text-muted">
                      {doneCount}/{totalCount}
                    </span>
                  }
                />
                {visibleChildren.map((child) => (
                  <BacklogItemRow
                    key={child.item_id}
                    item={child}
                    activeItemId={activeItemId}
                    indented
                  />
                ))}
              </Fragment>
            ))}
          </RowList>
        </Section>
      )}

      {standaloneFeatures.length > 0 && (
        <Section id="backlog-features" title="Features" count={standaloneFeatures.length}>
          <RowList label="Features de backlog">
            {standaloneFeatures.map((feature) => (
              <BacklogItemRow
                key={feature.item_id}
                item={feature}
                activeItemId={activeItemId}
              />
            ))}
          </RowList>
        </Section>
      )}
    </div>
  );
}
