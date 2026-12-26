import { useId, useState } from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "@/ui/cn";
import type { DiffFileData } from "./parseUnifiedDiff";

const COLLAPSE_LINE_THRESHOLD = 400;

function FilePathDisplay({ displayPath }: { displayPath: string }) {
  if (displayPath.includes(" → ")) {
    return <span className="truncate font-mono text-dense text-text-primary">{displayPath}</span>;
  }
  const slashIdx = displayPath.lastIndexOf("/");
  if (slashIdx <= 0) {
    return <span className="truncate font-mono text-dense text-text-primary">{displayPath}</span>;
  }
  const dir = displayPath.slice(0, slashIdx + 1);
  const base = displayPath.slice(slashIdx + 1);
  return (
    <span className="flex min-w-0 items-baseline font-mono text-dense">
      <span className="min-w-0 truncate text-text-secondary">{dir}</span>
      <span className="shrink-0 font-medium text-text-primary">{base}</span>
    </span>
  );
}

/**
 * Collapsible per-file unified diff block. Files exceeding 400 lines start
 * collapsed; horizontal scrolling is strictly contained inside the code frame.
 */
export function DiffFile({ file }: { file: DiffFileData }) {
  const [open, setOpen] = useState(() => file.lineCount <= COLLAPSE_LINE_THRESHOLD);
  const regionId = useId();

  return (
    <section className="min-w-0 border-b border-border-subtle bg-surface">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => setOpen((prev) => !prev)}
        className="flex min-h-touch w-full min-w-0 items-center gap-2.5 px-4 py-2 text-left transition-colors duration-150 ease-kb hover:bg-surface-subtle lg:min-h-12 lg:px-6"
      >
        <ChevronRight
          aria-hidden="true"
          strokeWidth={1.5}
          className={cn(
            "size-4 shrink-0 text-text-muted transition-transform duration-200 ease-kb",
            open && "rotate-90",
          )}
        />
        <span className="min-w-0 flex-1">
          <FilePathDisplay displayPath={file.displayPath} />
        </span>
        <span className="flex shrink-0 items-center gap-2 font-mono text-meta">
          {file.mode && <span className="text-signal-attention">{file.mode}</span>}
          {file.binary ? (
            <span className="text-text-muted">Binary file</span>
          ) : (
            <>
              <span className="num text-signal-pass">+{file.additions}</span>
              <span className="num text-signal-fail">−{file.deletions}</span>
            </>
          )}
        </span>
      </button>

      <div id={regionId} hidden={!open} className="min-w-0 px-4 pb-4 lg:px-6">
        {open &&
          (file.binary ? (
            <p className="rounded-control border border-border-strong bg-surface-subtle px-3 py-2 font-mono text-mono text-text-muted">
              Binary file
            </p>
          ) : (
            <div
              data-diff-scroll="true"
              tabIndex={0}
              aria-label={`Diff de ${file.displayPath}`}
              className="w-full min-w-0 overflow-x-auto rounded-control border border-border-strong bg-surface-subtle font-mono text-mono [content-visibility:auto]"
            >
              <table className="w-max min-w-full border-collapse">
                <tbody>
                  {file.hunks.map((hunk, hunkIdx) => (
                    <HunkRows key={`${file.id}-h-${hunkIdx}`} header={hunk.header} lines={hunk.lines} />
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </div>
    </section>
  );
}

function HunkRows({
  header,
  lines,
}: {
  header: string;
  lines: DiffFileData["hunks"][number]["lines"];
}) {
  return (
    <>
      <tr className="border-b border-border-subtle text-text-muted">
        <td aria-hidden="true" className="w-10 select-none px-2 py-0.5 text-right text-meta">
          …
        </td>
        <td aria-hidden="true" className="w-10 select-none border-r border-border-subtle px-2 py-0.5 text-right text-meta">
          …
        </td>
        <td className="px-3 py-0.5 whitespace-pre text-meta text-text-muted">{header}</td>
      </tr>
      {lines.map((line, lineIdx) => {
        const prefix = line.type === "add" ? "+" : line.type === "del" ? "-" : " ";
        return (
          <tr
            key={lineIdx}
            className={cn(
              line.type === "add" && "bg-diff-add-bg",
              line.type === "del" && "bg-diff-del-bg",
            )}
          >
            <td className="num w-10 select-none px-2 py-0.5 text-right text-meta text-text-muted">
              {line.oldNum ?? ""}
            </td>
            <td className="num w-10 select-none border-r border-border-subtle px-2 py-0.5 text-right text-meta text-text-muted">
              {line.newNum ?? ""}
            </td>
            <td
              className={cn(
                "px-3 py-0.5 whitespace-pre",
                line.type === "meta" ? "text-text-muted" : "text-text-primary",
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "mr-2 inline-block select-none",
                  line.type === "add" && "text-signal-pass",
                  line.type === "del" && "text-signal-fail",
                  (line.type === "context" || line.type === "meta") && "text-text-muted",
                )}
              >
                {prefix}
              </span>
              {line.text}
            </td>
          </tr>
        );
      })}
    </>
  );
}
