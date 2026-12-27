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

  it("says that the check already failed on the base", () => {
    const explained = explainTaskFailure({
      ...base,
      failure_cause: "check" as const,
      failure_reason:
        "Fallo del entorno anterior al cambio: la base sin modificar falla igual en t.py::a. Hay que arreglar la base.\n" +
        "Command `pytest` failed (exit_code=1):\nboom",
    });
    expect(explained.headline).toBe("El entorno ya fallaba antes del cambio");
    expect(explained.summary).toContain("t.py::a");
    const quoted = explainTaskFailure({
      ...base,
      failure_cause: "check" as const,
      failure_reason: "Fallo del entorno anterior al cambio: la base falla igual.\nusage limit reached",
    });
    expect(quoted.headline).toBe("El entorno ya fallaba antes del cambio");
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
