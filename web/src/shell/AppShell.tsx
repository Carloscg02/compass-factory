import { NavLink, Outlet, useMatch } from "react-router";
import { KMark } from "@/brand/KMark";
import { Wordmark } from "@/brand/Wordmark";
import { useRealtimeStatus } from "@/realtime/status";
import { cn } from "@/ui/cn";
import { Segmented } from "@/ui/Segmented";
import { TelemetryGlyph } from "@/ui/Status";
import { Monitor, Moon, Sun } from "lucide-react";
import type { ReactNode } from "react";
import { useTheme, type ThemePreference } from "@/hooks/useTheme";
import { useChatEnabled } from "@/features/chat/api";
import { SPACES, type Space } from "./spaces";

/* -------------------------------------------------------------------------- */
/* Space link — shared by TabBar (mobile) and Rail (desktop)                   */
/* -------------------------------------------------------------------------- */

function SpaceLink({ space, layout }: { space: Space; layout: "tab" | "rail" }) {
  const badge = space.useBadge?.() ?? 0;
  const available = space.useAvailable ? space.useAvailable() : true;
  const Icon = space.icon;
  if (!available) return null;
  return (
    <NavLink
      to={space.path}
      end={space.end}
      className={({ isActive }) =>
        cn(
          "relative flex items-center transition-colors duration-150 ease-kb active:opacity-70",
          layout === "tab"
            ? "min-h-touch flex-1 flex-col justify-center gap-0.5 text-meta"
            : "min-h-9 gap-3 rounded-control px-3 text-dense hover:bg-surface-subtle",
          isActive ? "text-text-primary font-medium" : "text-text-muted hover:text-text-primary",
          layout === "rail" && isActive && "bg-surface-subtle",
        )
      }
    >
      <span className="relative">
        <Icon aria-hidden="true" className={layout === "tab" ? "size-5.5" : "size-4.5"} strokeWidth={1.5} />
        {badge > 0 && layout === "tab" && (
          <span
            aria-hidden="true"
            className="num absolute -top-1 -right-2.5 bg-surface px-0.5 font-mono text-meta leading-none font-semibold text-signal-attention"
          >
            {badge}
          </span>
        )}
      </span>
      <span>{space.label}</span>
      {badge > 0 && (
        <span
          className={cn(
            "num font-mono text-meta",
            layout === "tab"
              ? "sr-only"
              : "ml-auto inline-flex items-center font-semibold text-signal-attention",
          )}
        >
          <span>{badge}</span>
          <span className="sr-only"> pendientes</span>
        </span>
      )}
    </NavLink>
  );
}

export function TabBar() {
  return (
    <nav
      aria-label="Espacios"
      className="fixed inset-x-0 bottom-0 z-30 border-t border-border-subtle bg-surface pb-safe pl-safe pr-safe lg:hidden"
    >
      <div className="flex h-tabbar items-stretch">
        {SPACES.map((space) => (
          <SpaceLink key={space.id} space={space} layout="tab" />
        ))}
      </div>
    </nav>
  );
}

/* -------------------------------------------------------------------------- */
/* Theme + connection                                                          */
/* -------------------------------------------------------------------------- */

const THEME_OPTIONS = [
  { value: "system", label: <Monitor aria-hidden="true" className="size-4" strokeWidth={1.5} />, ariaLabel: "Tema del sistema" },
  { value: "light", label: <Sun aria-hidden="true" className="size-4" strokeWidth={1.5} />, ariaLabel: "Tema claro" },
  { value: "dark", label: <Moon aria-hidden="true" className="size-4" strokeWidth={1.5} />, ariaLabel: "Tema oscuro" },
] as const;

export function ThemeToggle({ className }: { className?: string }) {
  const { preference, setPreference } = useTheme();
  return (
    <Segmented<ThemePreference>
      label="Tema"
      size="sm"
      options={THEME_OPTIONS}
      value={preference}
      onChange={setPreference}
      className={className}
    />
  );
}

export function ConnectionIndicator({ className, showLabel = false }: { className?: string; showLabel?: boolean }) {
  const status = useRealtimeStatus();
  if (status === "idle") return null;
  const live = status === "live";
  return (
    <span
      role="status"
      data-realtime={status}
      className={cn(
        "inline-flex items-center text-meta text-text-muted",
        showLabel ? "gap-2 font-mono uppercase tracking-wide" : "gap-1.5",
        className,
      )}
    >
      <TelemetryGlyph live={live} />
      <span className={live && !showLabel ? "sr-only" : undefined}>
        {live ? "En vivo" : status === "connecting" ? "Conectando…" : "Reconectando…"}
      </span>
    </span>
  );
}

export function Rail() {
  return (
    <aside className="sticky top-(--update-bar) hidden h-[calc(100dvh-var(--update-bar))] w-rail shrink-0 flex-col border-r border-border-subtle bg-surface lg:flex">
      <div className="flex h-14 items-center px-5">
        <Wordmark className="h-5 w-auto text-text-primary" />
      </div>
      <nav aria-label="Espacios" className="flex flex-col gap-0.5 px-2">
        {SPACES.map((space) => (
          <SpaceLink key={space.id} space={space} layout="rail" />
        ))}
      </nav>
      <div className="mt-auto flex flex-col gap-3 border-t border-border-subtle px-4 py-4">
        <ConnectionIndicator showLabel />
        <ThemeToggle className="self-start" />
      </div>
    </aside>
  );
}

/* -------------------------------------------------------------------------- */
/* ViewHeader — the single h1 of every view                                    */
/* -------------------------------------------------------------------------- */

export function ViewHeader({
  title,
  actions,
  leading,
  subtitle,
  displayTitle = true,
}: {
  title: string;
  actions?: ReactNode;
  /** Replaces the mobile brand mark (e.g. a Back button in detail views). */
  leading?: ReactNode;
  subtitle?: ReactNode;
  /** Uses dot-matrix Doto display typography for short space titles. */
  displayTitle?: boolean;
}) {
  return (
    <header className="sticky top-(--update-bar) z-20 border-b border-border-subtle bg-surface pt-safe-below-bar">
      <div className="flex min-h-14 items-center gap-3 px-4 lg:px-6">
        {leading ?? <KMark compact className="h-5 w-auto shrink-0 text-text-primary lg:hidden" />}
        <div className="flex min-w-0 flex-1 flex-col">
          <h1
            className={cn(
              "truncate text-title lg:text-view",
              displayTitle ? "font-display font-bold tracking-normal" : "font-semibold tracking-tight",
            )}
          >
            {title}
          </h1>
          {subtitle && <div className="truncate text-meta text-text-muted">{subtitle}</div>}
        </div>
        <ConnectionIndicator className="lg:hidden" />
        {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
      </div>
    </header>
  );
}

/* -------------------------------------------------------------------------- */
/* AppShell                                                                    */
/* -------------------------------------------------------------------------- */

export function AppShell({ children }: { children?: ReactNode }) {
  // An open chat thread uses the whole phone screen; its Back button leads out.
  const inThread = useMatch("/chat/:threadId") !== null;
  const fullScreen = useChatEnabled() !== false && inThread;
  return (
    <div className="flex min-h-dvh w-full bg-surface">
      <Rail />
      <main className={cn("min-w-0 flex-1 pl-safe pr-safe lg:pl-0", !fullScreen && "pb-tabbar")}>
        <div className="w-full max-w-wide min-w-0 lg:min-h-dvh lg:border-r lg:border-border-subtle">
          {children ?? <Outlet />}
        </div>
      </main>
      {!fullScreen && <TabBar />}
    </div>
  );
}
