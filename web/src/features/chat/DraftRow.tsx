import { useState } from "react";
import { Link } from "react-router";
import { priorityClass } from "@/features/backlog/backlogStatus";
import { Button } from "@/ui/Button";
import { cn } from "@/ui/cn";
import { Disclosure } from "@/ui/Disclosure";
import { SignalLabel } from "@/ui/Status";
import { reviewName, useLocal } from "./localText";
import { Prose } from "./Prose";
import type { ChatItem } from "./types";

/** An answer meant to be a backlog item: what the agent proposes, before anybody saves it. */
export function DraftRow({ item, onReview }: { item: ChatItem; onReview: (draft: ChatItem) => void }) {
  const [open, setOpen] = useState(false);
  const { mode, card, saved } = item.data;
  // Saved from another screen, or by an answer that got lost, while it was being corrected here.
  const pending = Boolean(useLocal(reviewName(item.id)));
  const [before, ...rest] = item.body.split(/^<<<FICHA[ \t]*$/m);
  // What the agent says after the item is often the warning that matters most.
  const after = rest[0]?.split(/^FICHA>>>[ \t]*$/m)[1]?.trim();
  if (!card) {
    return (
      <div className="flex min-w-0 flex-col gap-3">
        {before.trim() && <Prose text={before} />}
        {rest.length > 0 && (
          <p className="text-dense whitespace-pre-wrap break-words text-text-secondary lg:text-meta">
            {rest.join("").replace(/^FICHA>>>[ \t]*$/gm, "").trim()}
          </p>
        )}
      </div>
    );
  }
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {before.trim() && <Prose text={before} />}
      <section
        aria-label={`Propuesta: ${card.title}`}
        className="flex min-w-0 flex-col gap-2 border-y border-border-subtle py-3"
      >
        <p className="font-mono text-meta font-medium uppercase tracking-wide text-text-muted">
          // {mode === "create" ? "Ficha nueva" : "Cambios en la ficha"}
          <span className={cn("ml-2", priorityClass(card.priority))}>{card.priority}</span>
        </p>
        <h2 className="text-title font-semibold break-words text-text-primary">{card.title}</h2>
        {card.summary && <p className="text-body break-words text-text-secondary lg:text-dense">{card.summary}</p>}
        {card.details_md && (
          <Disclosure summary="Detalles" open={open} onOpenChange={setOpen}>
            <Prose text={card.details_md} />
          </Disclosure>
        )}
        {saved ? (
          <p className="flex min-w-0 flex-wrap items-center gap-x-2 text-dense lg:text-meta">
            <SignalLabel tone="pass">Guardada</SignalLabel>
            <Link to={`/backlog/${encodeURIComponent(saved.item_id)}`} className="min-w-0 py-2 break-words underline underline-offset-2">
              {saved.title}
            </Link>
          </p>
        ) : null}
        {(!saved || pending) && (
          <Button
            size="sm"
            variant={saved ? "secondary" : "primary"}
            className="self-start"
            onClick={() => onReview(item)}
          >
            {saved ? "Revisar corrección" : mode === "create" ? "Revisar y crear" : "Revisar cambios"}
          </Button>
        )}
      </section>
      {after && <Prose text={after} />}
    </div>
  );
}
