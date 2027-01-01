import { describe, expect, it } from "vitest";
import { explainTaskFailure } from "@/features/task/failureExplain";

const base = {
  failure_cause: "audit" as const,
  failed_stage: "review",
  recommended_reason: "Solicitar una nueva auditoría independiente limpia.",
  pause: null,
};

describe("explainTaskFailure", () => {
  it.each(["stale-selection", "usage limit reached"])(
    "shows an unconfirmed blocker without calling it a rejection or a quota (%s)",
    (cause) => {
      const explained = explainTaskFailure({
        ...base,
        failure_reason:
          "Auditoría inconclusa: contradictory verdict. Reintente review.\n" +
          "Bloqueos señalados, sin confirmar:\n" +
          `1. [MAJOR] ${cause} (app.py:1)`,
      });
      expect(explained.headline).toBe("La auditoría no fue concluyente");
      expect(explained.summary).toContain("sin confirmar");
      expect(explained.highlights).toHaveLength(1);
      expect(explained.highlights[0]).toContain(cause);
      expect(explained.nextStep).toBe(base.recommended_reason);
    },
  );

  it("warns that an unreadable report may contain blockers", () => {
    const explained = explainTaskFailure({
      ...base,
      failure_reason:
        "Auditoría inconclusa: incomplete audit envelope. Reintente review.\n" +
        "El informe no se pudo leer y puede contener bloqueos. Consulta el original.",
    });
    expect(explained.headline).toBe("La auditoría no fue concluyente");
    expect(explained.summary).toContain("puede contener bloqueos");
  });

  it("keeps rejections and real quota stops as they were", () => {
    const rejection = explainTaskFailure({ ...base, failure_reason: "review: REQUEST_CHANGES." });
    expect(rejection.headline).toBe("El Auditor independiente pidió cambios antes de aprobar");
    const quota = explainTaskFailure({
      ...base,
      failure_cause: "agent" as const,
      failure_reason: "usage limit reached",
    });
    expect(quota.headline).toBe("Se agotó la cuota del modelo");
  });
});

describe("explainTaskFailure · call budget pause", () => {
  it("uses the call budget copy without reporting zero rejected builds", () => {
    const explained = explainTaskFailure({
      ...base,
      failure_reason: "Presupuesto de llamadas de la tarea agotado: límite alcanzado.",
      pause: {
        id: 58,
        kind: "call_budget",
        stage: "code_audit",
        reasons: ["balance"],
        explanation: "Se agotó el límite de llamadas de la tarea.",
        rejections: 0,
        limit: 0,
        revision: "abc",
        calls_left: 0,
        calls_used: 10,
        calls_limit: 10,
        calls_remaining: 0,
        audit_step: null,
        detail: null,
        max_corrections: 1,
        options: [
          { id: "continue", label: "Continuar con 5 más", description: "Añade 5 llamadas." },
        ],
      },
    });
    expect(explained.headline).not.toBe("Revisión en pausa antes de otra construcción");
    expect(explained.headline).toContain("Llamadas");
    expect(explained.summary).toContain("Se agotó el límite de llamadas de la tarea");
    expect(explained.summary).not.toContain("Construcciones rechazadas");
  });
});
