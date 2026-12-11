import { useState } from "react";
import { Plus } from "lucide-react";
import { KMark } from "@/brand/KMark";
import { Wordmark } from "@/brand/Wordmark";
import { ViewHeader, ThemeToggle } from "@/shell/AppShell";
import { Button } from "@/ui/Button";
import { ConsoleBlock, Disclosure } from "@/ui/Disclosure";
import { SelectField, TextArea, TextField, Toggle } from "@/ui/Field";
import { MetaSep, Row, RowButton, Section } from "@/ui/Layout";
import { OptionRows } from "@/ui/OptionRows";
import { ProgressLine } from "@/ui/ProgressLine";
import { Segmented } from "@/ui/Segmented";
import { Sheet } from "@/ui/Sheet";
import { EmptyState, ErrorState, SkeletonRows } from "@/ui/States";
import { SignalGlyph, SignalLabel, StatusLabel, TelemetryGlyph } from "@/ui/Status";
import { TASK_STATUSES } from "@/domain/status";

/** Internal visual reference of every primitive (VITE_ENABLE_KITCHEN=1 only). */
export function KitchenView() {
  const [filter, setFilter] = useState<"all" | "active" | "done" | "failed">("all");
  const [option, setOption] = useState<number | null>(1);
  const [consoleOpen, setConsoleOpen] = useState(true);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [pause, setPause] = useState(true);

  return (
    <>
      <ViewHeader
        title="Kitchen"
        subtitle="Primitivas del lienzo kband"
        actions={
          <Button variant="primary" size="sm" onClick={() => setSheetOpen(true)}>
            <Plus aria-hidden="true" className="size-4" strokeWidth={1.5} />
            Nueva
          </Button>
        }
      />

      <Section title="Marca" id="k-brand">
        <div className="flex flex-wrap items-center gap-8 border-b border-border-subtle px-4 py-6 lg:px-6">
          <KMark title="kband" className="h-12 w-auto" />
          <Wordmark className="h-8 w-auto" />
          <ThemeToggle />
        </div>
      </Section>

      <Section title="Estados" id="k-status">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3 border-b border-border-subtle px-4 py-4 lg:px-6">
          {TASK_STATUSES.map((status) => (
            <StatusLabel key={status} status={status} />
          ))}
          <SignalLabel tone="attention">ADR pendiente</SignalLabel>
          <SignalLabel tone="pass">Pass</SignalLabel>
          <SignalLabel tone="fail">Fail</SignalLabel>
          <span className="inline-flex items-center gap-2 font-mono text-meta uppercase tracking-wide text-text-muted">
            <TelemetryGlyph live />
            <span>SSE vivo</span>
          </span>
        </div>
      </Section>

      <Section title="En curso" count={1} tone="running" id="k-live">
        <div className="relative">
          <Row
            className="border-b-0"
            leading={<SignalGlyph tone="running" active />}
            title="Añadir exportación CSV de métricas"
            meta={
              <>
                <span>kband-factory</span>
                <MetaSep />
                <span className="font-mono">build</span>
                <span className="num">3/5</span>
              </>
            }
            trailing={<span className="num font-mono">04:12</span>}
          />
          <ProgressLine value={0.6} label="Progreso: etapa 3 de 5" />
          <div className="border-b border-border-subtle px-4 pb-3 lg:px-6">
            <Disclosure summary="Consola" hint="3" open={consoleOpen} onOpenChange={setConsoleOpen}>
              <ConsoleBlock
                label="Consola de la tarea"
                lines={["$ pytest -q", "........................ [100%]", "362 passed in 33.5s"]}
              />
            </Disclosure>
          </div>
        </div>
      </Section>

      <Section title="Decisión ADR" tone="attention" id="k-adr">
        <OptionRows
          name="kitchen-adr"
          legend="¿Dónde persistir las sesiones?"
          numbered
          value={option}
          onChange={setOption}
          options={[
            { value: 1, title: "SQLite WAL existente", description: "Cero dependencias nuevas; reutiliza factory.db.", hint: "recomendada" },
            { value: 2, title: "Fichero JSONL por sesión", description: "Más simple de inspeccionar; sin transacciones." },
            { value: 3, title: "Redis", description: "Rápido, pero añade un servicio a la VPS." },
          ]}
        />
        <div className="flex justify-end gap-2 border-b border-border-subtle px-4 py-3 lg:px-6">
          <Button variant="ghost">Pedir cambios</Button>
          <Button variant="primary" disabled={option === null}>
            Decidir
          </Button>
        </div>
      </Section>

      <Section
        title="Recientes"
        id="k-recent"
        action={
          <Segmented
            label="Filtrar por estado"
            size="sm"
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: "Todas" },
              { value: "active", label: "Activas" },
              { value: "done", label: "Completadas" },
              { value: "failed", label: "Fallidas" },
            ]}
          />
        }
      >
        <RowButton
          leading={<SignalGlyph tone="pass" />}
          title="Refactor del parser de diffs"
          meta={
            <>
              <span>kband-factory</span>
              <MetaSep />
              <span className="num">+128 −34</span>
            </>
          }
          trailing={<span className="num">hace 2 h</span>}
        />
        <RowButton
          leading={<SignalGlyph tone="fail" />}
          title="Migrar SSE a cursor compuesto"
          meta={<span>kband-factory</span>}
          trailing={<span className="num">ayer</span>}
        />
      </Section>

      <Section title="Loading" id="k-loading">
        <SkeletonRows count={2} />
      </Section>
      <Section title="Empty" id="k-empty">
        <EmptyState
          title="Nada requiere tu atención"
          description="Las decisiones ADR y aprobaciones aparecerán aquí."
          action={<Button size="sm">Nueva tarea</Button>}
        />
      </Section>
      <Section title="Error" id="k-error">
        <ErrorState error={new Error("Servidor no disponible (503).")} onRetry={() => undefined} />
      </Section>

      <Sheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        title="Nueva tarea"
        description="Se encolará en la fábrica"
        footer={
          <>
            <Button variant="ghost" onClick={() => setSheetOpen(false)}>
              Cancelar
            </Button>
            <Button variant="primary">Crear</Button>
          </>
        }
      >
        <div className="flex flex-col gap-4 px-4 py-4 lg:px-6">
          <SelectField label="Repositorio" options={[{ value: "kband", label: "kband-factory" }]} />
          <TextField label="Título" placeholder="Qué hay que construir" />
          <TextArea label="Contexto" hint="Opcional. Se inyecta como context_brief." />
          <Toggle label="Pausar tras la spec" checked={pause} onChange={setPause} />
        </div>
      </Sheet>
    </>
  );
}
