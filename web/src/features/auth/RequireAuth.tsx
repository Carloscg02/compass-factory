import type { ReactNode } from "react";
import { Navigate, Outlet, useLocation } from "react-router";
import { KMark } from "@/brand/KMark";
import { useSession } from "@/hooks/useSession";
import { RealtimeProvider } from "@/realtime/RealtimeProvider";
import { ErrorState } from "@/ui/States";
import { buildLoginPath } from "./redirect";

export function RequireAuth({ children }: { children?: ReactNode }) {
  const location = useLocation();
  const sessionQuery = useSession();

  if (sessionQuery.isPending) {
    return (
      <main
        role="status"
        aria-label="Comprobando sesión"
        className="flex min-h-dvh w-full items-center justify-center bg-surface"
      >
        <KMark loading className="h-12 w-auto text-text-muted" />
      </main>
    );
  }

  if (sessionQuery.isError) {
    return (
      <main className="flex min-h-dvh w-full items-center justify-center bg-surface px-4">
        <div className="w-full max-w-reading border-t border-border-subtle">
          <ErrorState
            title="No se pudo comprobar la sesión"
            error={sessionQuery.error}
            onRetry={() => void sessionQuery.refetch()}
          />
        </div>
      </main>
    );
  }

  if (!sessionQuery.data?.authenticated) {
    const target =
      sessionQuery.data?.mode === "logged_out"
        ? "/login"
        : buildLoginPath(location.pathname, location.search);
    return <Navigate to={target} replace />;
  }

  return <RealtimeProvider>{children ?? <Outlet />}</RealtimeProvider>;
}
