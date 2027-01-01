import { useState } from "react";
import { useNavigate } from "react-router";
import { useLogoutMutation } from "@/hooks/useSession";
import { ThemeToggle, ViewHeader } from "@/shell/AppShell";
import { Button } from "@/ui/Button";
import { Section } from "@/ui/Layout";
import { errorMessage } from "@/ui/States";
import { BotsPanel } from "./BotsPanel";
import { BudgetPanel } from "./BudgetPanel";
import { MetricsTable } from "./MetricsTable";
import { PresetPanel } from "./PresetPanel";

export function FactoryView() {
  const navigate = useNavigate();
  const logoutMutation = useLogoutMutation();
  const [logoutError, setLogoutError] = useState<string | null>(null);

  async function handleLogout() {
    setLogoutError(null);
    try {
      await logoutMutation.mutateAsync();
      navigate("/login", { replace: true });
    } catch (err) {
      setLogoutError(errorMessage(err));
    }
  }

  return (
    <>
      <ViewHeader title="Fábrica" />

      <Section id="factory-models" title="Modelos y presets">
        <PresetPanel />
      </Section>

      <Section id="factory-budget" title="Límite de llamadas">
        <BudgetPanel />
      </Section>

      <Section id="factory-bots" title="Bots conectados">
        <BotsPanel />
      </Section>

      <Section id="factory-metrics" title="Métricas por workflow">
        <MetricsTable />
      </Section>

      <Section id="factory-session" title="Apariencia y sesión">
        <div className="divide-y divide-border-subtle border-b border-border-subtle">
          <div className="flex min-h-14 flex-wrap items-center justify-between gap-3 px-4 py-3 lg:min-h-12 lg:px-6">
            <div className="flex flex-col">
              <span className="text-body font-medium text-text-primary lg:text-dense">
                Tema
              </span>
              <span className="text-meta text-text-muted">
                Sistema, claro u oscuro.
              </span>
            </div>
            <ThemeToggle />
          </div>

          <div className="flex min-h-14 flex-wrap items-center justify-between gap-3 px-4 py-3 lg:min-h-12 lg:px-6">
            <div className="flex flex-col">
              <span className="text-body font-medium text-text-primary lg:text-dense">
                Sesión del operador
              </span>
              <span className="text-meta text-text-muted">
                Cierra la cookie de sesión en este dispositivo.
              </span>
              {logoutError && (
                <p role="alert" className="mt-1 text-meta text-signal-fail">
                  {logoutError}
                </p>
              )}
            </div>
            <Button
              variant="danger"
              busy={logoutMutation.isPending}
              onClick={() => void handleLogout()}
            >
              Cerrar sesión
            </Button>
          </div>
        </div>
      </Section>
    </>
  );
}
