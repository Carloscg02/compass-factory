import { useState, type FormEvent } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router";
import { ApiError } from "@/api/client";
import { KMark } from "@/brand/KMark";
import { useLoginMutation, useSession } from "@/hooks/useSession";
import { Button } from "@/ui/Button";
import { TextField } from "@/ui/Field";
import { SignalGlyph } from "@/ui/Status";
import { sanitizeNextPath } from "./redirect";

function loginErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 401) {
    return "Token no válido.";
  }
  return "No se pudo iniciar sesión. Inténtalo de nuevo.";
}

export function LoginView() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const nextPath = sanitizeNextPath(searchParams.get("next"));
  const sessionQuery = useSession();
  const loginMutation = useLoginMutation();
  const [token, setToken] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  if (sessionQuery.data?.authenticated) {
    return <Navigate to={nextPath} replace />;
  }

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = token.trim();
    if (!trimmed) {
      setValidationError("Introduce el token de acceso.");
      return;
    }
    setValidationError(null);
    loginMutation.mutate(trimmed, {
      onSuccess: () => {
        void navigate(nextPath, { replace: true });
      },
    });
  };

  return (
    <main className="flex min-h-dvh w-full items-center justify-center bg-surface px-4 py-8 pl-safe pr-safe">
      <div className="flex w-full max-w-sm flex-col gap-6">
        <div className="flex flex-col items-start gap-4">
          <KMark className="h-12 w-auto text-text-primary" />
          <div className="flex flex-col gap-1">
            <h1 className="font-display text-display font-bold tracking-normal text-text-primary">Accede a kband</h1>
            <p className="text-dense text-text-secondary">
              Introduce el token configurado en el servidor para abrir sesión.
            </p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
          <TextField
            label="Token de acceso"
            type="password"
            name="token"
            autoComplete="current-password"
            placeholder="••••••••••••••••"
            value={token}
            onChange={(event) => {
              setToken(event.target.value);
              if (validationError) setValidationError(null);
            }}
            error={validationError}
            disabled={loginMutation.isPending}
          />

          {loginMutation.isError && (
            <div
              role="alert"
              className="flex items-center gap-2 border-t border-border-subtle pt-3 text-dense text-signal-fail"
            >
              <SignalGlyph tone="fail" />
              <span>{loginErrorMessage(loginMutation.error)}</span>
            </div>
          )}

          <Button type="submit" variant="primary" busy={loginMutation.isPending} className="w-full">
            Entrar
          </Button>
        </form>
      </div>
    </main>
  );
}
