import { memo } from "react";
import Markdown from "react-markdown";
import { Link } from "react-router";
import { cn } from "@/ui/cn";
import { blocks } from "./model";

const PROSE = cn(
  "min-w-0 space-y-3 text-body text-text-primary break-words lg:text-dense",
  "[&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5 [&_li]:my-1",
  "[&_h1]:text-title [&_h1]:font-semibold [&_h2]:text-title [&_h2]:font-semibold [&_h3]:font-semibold",
  "[&_a]:underline [&_blockquote]:text-text-secondary [&_p+p]:mt-3",
  "[&_code]:rounded-control [&_code]:bg-surface-subtle [&_code]:px-1 [&_code]:font-mono [&_code]:text-mono",
  "[&_pre]:overflow-x-auto [&_pre]:rounded-control [&_pre]:border [&_pre]:border-border-strong [&_pre]:bg-surface-subtle [&_pre]:p-3 [&_pre_code]:px-0",
);

const PROSE_DENSE = cn(
  "min-w-0 space-y-1 text-meta text-text-secondary break-words",
  "[&_ul]:list-disc [&_ul]:pl-4 [&_ol]:list-decimal [&_ol]:pl-4 [&_li]:my-0.5",
  "[&_strong]:font-medium [&_strong]:text-text-primary",
  "[&_a]:underline [&_blockquote]:text-text-secondary",
  "[&_code]:rounded-control [&_code]:bg-surface-subtle [&_code]:px-1 [&_code]:font-mono [&_code]:text-mono [&_code]:text-text-primary",
  "[&_pre]:overflow-x-auto [&_pre]:rounded-control [&_pre]:border [&_pre]:border-border-strong [&_pre]:bg-surface-subtle [&_pre]:p-3 [&_pre_code]:px-0",
);

/** The pages of kband an agent is told about. */
const INSIDE = /^\/(tasks|backlog)\/[\w-]+$/;

const LINKS = {
  a: ({ href, children }: { href?: string; children?: React.ReactNode }) =>
    // Without an address: one that is not of the web, such as a file of the server.
    !href ? (
      <code>{children}</code>
    ) : INSIDE.test(href) ? (
      <Link to={href}>{children}</Link>
    ) : (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ),
  // An image would make the phone call whatever address the agent wrote.
  img: ({ alt }: { alt?: string }) => <span className="text-text-muted">[imagen: {alt}]</span>,
};

const Block = memo(function Block({ text }: { text: string }) {
  return <Markdown components={LINKS}>{text}</Markdown>;
});

/** Markdown written by an agent. While it streams, only its last block is parsed again. */
export function Prose({ text, dense = false }: { text: string; dense?: boolean }) {
  return (
    <div className={dense ? PROSE_DENSE : PROSE}>
      {blocks(text).map((block, index) => (
        <Block key={index} text={block} />
      ))}
    </div>
  );
}
