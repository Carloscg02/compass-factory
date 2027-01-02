import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Outlet, Route, Routes } from "react-router";
import { expect, it } from "vitest";
import type { ApprovalSummary, VerificationEvidence } from "@/api/types";
import { EvidenceTab } from "@/features/evidence/EvidenceTab";
import task from "../fixtures/api/task-completed.json";

const digest = "f1".repeat(32);
const image = {
  ...task.verification_evidence.artifacts[0],
  path: "móvil/entrada 1.png",
  sha256: digest,
  build_digest: "ab".repeat(32),
};
const receipt = {
  ...task.verification_evidence,
  candidate_digest: "cd".repeat(32),
  attempt: 2,
  artifacts: [image],
};
const imageUrl = "/api/tasks/task-completed-004/artifacts/m%C3%B3vil/entrada%201.png?v=";

function tab(
  verification: VerificationEvidence | null,
  stale: boolean | "unknown" = false,
  approvalSummary?: ApprovalSummary | null,
  criterionEvidence?: unknown,
) {
  const detail: Record<string, unknown> = {
    ...task,
    verification_evidence: verification,
    approval_summary: approvalSummary ?? null,
  };
  if (stale === "unknown") {
    delete detail.evidence_stale;
  } else {
    detail.evidence_stale = stale;
  }
  if (criterionEvidence !== undefined) {
    detail.criterion_evidence = criterionEvidence;
  }
  return (
    <MemoryRouter>
      <Routes>
        <Route element={<Outlet context={{ detail }} />}>
          <Route index element={<EvidenceTab />} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

it("only shows receipt media and replaces the open image when its bytes change", () => {
  const { rerender } = render(tab(receipt));
  expect(screen.queryByAltText("home-mobile.png")).toBeNull();
  expect(screen.getByText("Intento 2")).toBeVisible();
  expect(screen.getByText("Fuentes cdcdcdcdcdcd")).toBeVisible();
  expect(screen.getByText("Build abababababab")).toBeVisible();
  expect(screen.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  const viewer = within(screen.getByRole("dialog"));
  expect(viewer.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);

  const changed = digest.slice(0, -1) + "0";
  rerender(tab({ ...receipt, artifacts: [{ ...image, sha256: changed }] }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByAltText(image.path)).toHaveAttribute("src", imageUrl + changed);
});

it.each(["task", "receipt"])("hides stale media and closes the viewer on a %s update", (scope) => {
  const { rerender } = render(tab(receipt));
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  expect(screen.getByRole("dialog")).toBeVisible();

  rerender(tab({ ...receipt, evidence_stale: scope === "receipt" }, scope === "task"));
  expect(screen.getByRole("alert")).toHaveTextContent("Evidencia desactualizada");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByAltText(image.path)).toBeNull();
  expect(screen.getByText("pytest")).toBeVisible();
});

it("identifies historical media without a digest in the preview and viewer", () => {
  render(tab(task.verification_evidence));
  const images = within(screen.getByRole("region", { name: "Capturas" }));
  expect(images.getByText("Histórico sin huella")).toBeVisible();
  expect(images.getByAltText("home-mobile.png")).toHaveAttribute(
    "src", "/api/tasks/task-completed-004/artifacts/home-mobile.png",
  );
  fireEvent.click(images.getByRole("button", { name: /Ampliar/ }));
  expect(within(screen.getByRole("dialog")).getByText("Histórico sin huella")).toBeVisible();
});

it("keeps the criteria of the exploration pending while the first build runs", () => {
  render(tab({
    ...receipt,
    checks: [],
    artifacts: [],
    all_checks_passed: false,
    check_outcome: "pending",
    candidate_digest: null,
    evidence_stale: true,
  }, true));
  expect(screen.getByText("Pendiente de verificar")).toBeVisible();
  expect(screen.queryByText("Evidencia desactualizada")).toBeNull();
  expect(screen.queryByText("Verificación anterior")).toBeNull();
});

it.each([
  ["pending", null, "Pendiente de verificar"],
  ["absent", digest, "Sin pruebas técnicas"],
] as const)("never shows a receipt with %s checks as passed or failed", (outcome, bound, label) => {
  render(tab({
    ...receipt,
    checks: [],
    artifacts: [],
    all_checks_passed: false,
    check_outcome: outcome,
    candidate_digest: bound,
  }));
  expect(screen.getByText(label)).toBeVisible();
  expect(screen.queryByText("Superadas")).toBeNull();
  expect(screen.queryByText("Fallidas")).toBeNull();
});

it.each(["failed checks", "diagnostic artifact"])("marks %s as diagnostic", (reason) => {
  render(tab({
    ...receipt,
    all_checks_passed: reason !== "failed checks",
    artifacts: [{ ...image, diagnostic: reason === "diagnostic artifact" }],
  }));
  expect(screen.getByText("Diagnóstico")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  expect(within(screen.getByRole("dialog")).getByText("Diagnóstico")).toBeVisible();
});

it("offers retry for broken thumbnails and the full image without falling back to unversioned bytes", () => {
  render(tab(receipt));
  fireEvent.error(screen.getByAltText(image.path));
  expect(screen.getByRole("alert")).toHaveTextContent("Archivo no disponible");
  fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
  expect(screen.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  const viewer = within(screen.getByRole("dialog"));
  fireEvent.error(viewer.getByAltText(image.path));
  fireEvent.click(viewer.getByRole("button", { name: "Reintentar" }));
  expect(viewer.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);
});

it("uses the video digest on first load and retry and marks diagnostic videos", () => {
  const video = { ...image, path: "demo.mp4", kind: "video", mime_type: "video/mp4", diagnostic: true };
  render(tab({ ...receipt, artifacts: [video] }));
  const videos = within(screen.getByRole("region", { name: "Vídeos" }));
  const url = "/api/tasks/task-completed-004/artifacts/demo.mp4?v=" + digest;
  expect(videos.getByLabelText(video.path)).toHaveAttribute("src", url);
  expect(videos.getByText("Diagnóstico")).toBeVisible();
  fireEvent.error(videos.getByLabelText(video.path));
  fireEvent.click(videos.getByRole("button", { name: "Reintentar" }));
  expect(videos.getByLabelText(video.path)).toHaveAttribute("src", url);
});

it("closes the viewer when the stage changes even if the same bytes are reused", () => {
  const { rerender } = render(tab(receipt));
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  rerender(tab({ ...receipt, stage_id: "verify" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Etapa verify")).toBeVisible();
});

it("clears the gallery when the task detail withdraws the receipt", () => {
  const { rerender } = render(tab(receipt));
  rerender(tab(null));
  expect(screen.queryByRole("region", { name: "Capturas" })).toBeNull();
  expect(screen.getByText("Esta tarea aún no tiene evidencias visuales")).toBeVisible();
});

it("surfaces an unobserved capture without claiming a failed technical check", () => {
  render(tab({ ...receipt, missing_captures: ["filtro-movil"] }));
  expect(screen.getByText(/Falta la captura/)).toHaveTextContent("filtro-movil");
  expect(screen.getByText("Superadas")).toBeVisible();
});

it("renders current captures and missing capture notice before the verification receipt", () => {
  const { rerender } = render(tab(receipt));
  const captures = screen.getByRole("region", { name: "Capturas" });
  const receiptRegion = screen.getByRole("region", { name: "Recibo de verificación" });
  expect(
    captures.compareDocumentPosition(receiptRegion) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();

  rerender(tab({ ...receipt, missing_captures: ["filtro-movil"] }));
  const missingNotice = screen.getByText(/Falta la captura/);
  const receiptAfter = screen.getByRole("region", { name: "Recibo de verificación" });
  expect(
    missingNotice.compareDocumentPosition(receiptAfter) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("groups two or more test_tampering risk rules into one collapsible summary row", () => {
  const flaggedReceipt: VerificationEvidence = {
    ...receipt,
    risk_level: "high_risk",
    triggered_risk_rules: [
      "max_diff_lines:450>400",
      "test_tampering:destructive edit a",
      "test_tampering:destructive edit b",
    ],
  };
  const summary: ApprovalSummary = {
    change_summary: "Cambio amplio.",
    change_summary_missing: false,
    risk_level: "high_risk",
    risk_label: "Riesgo alto · requiere revisión humana",
    risk_rules: [
      {
        code: "max_diff_lines:450>400",
        label: "Tamaño del diff",
        explanation: "El cambio modifica 450 líneas.",
      },
      {
        code: "test_tampering:destructive edit a",
        label: "Cambios en pruebas",
        explanation: "Edición destructiva en prueba A.",
      },
      {
        code: "test_tampering:destructive edit b",
        label: "Cambios en pruebas",
        explanation: "Edición destructiva en prueba B.",
      },
    ],
    checks: {
      total: 1,
      passed_count: 1,
      failed_count: 0,
      passed_commands: ["pytest"],
      failed_commands: [],
      summary: "1/1 comprobación superada",
    },
    tampering_flagged: true,
    tampering_audit: null,
  };
  render(tab(flaggedReceipt, false, summary));
  const risk = within(screen.getByRole("region", { name: "Riesgo de entrega" }));
  expect(risk.getByText("El cambio modifica 450 líneas.")).toBeVisible();
  expect(risk.queryByText("Edición destructiva en prueba A.")).toBeNull();
  const toggle = risk.getByRole("button", { name: "Ver detalle (2)" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);
  expect(risk.getByText("Edición destructiva en prueba A.")).toBeVisible();
  expect(risk.getByText("Edición destructiva en prueba B.")).toBeVisible();
});

it("attenuates approved tampering alert, folds long reason lists and keeps required copy", () => {
  const reasons = [
    "destructive edit in tests/test_a.py (-1 lines)",
    "destructive edit in tests/test_b.py (-2 lines)",
    "destructive edit in tests/test_c.py (-3 lines)",
    "destructive edit in tests/test_d.py (-4 lines)",
  ];
  const flaggedReceipt: VerificationEvidence = {
    ...receipt,
    all_checks_passed: true,
    tampering: {
      flagged: true,
      deleted_test_files: [],
      modified_test_files: ["tests/test_a.py"],
      added_skip_markers: [],
      modified_check_configs: [],
      reasons,
    },
    triggered_risk_rules: reasons.map((reason) => `test_tampering:${reason}`),
  };
  const approvedSummary: ApprovalSummary = {
    change_summary: "Cambio revisado.",
    change_summary_missing: false,
    risk_level: "high_risk",
    risk_label: "Riesgo alto · requiere revisión humana",
    risk_rules: [],
    checks: {
      total: 1,
      passed_count: 1,
      failed_count: 0,
      passed_commands: ["pytest"],
      failed_commands: [],
      summary: "1/1 comprobación superada",
    },
    tampering_flagged: true,
    tampering_audit: {
      status: "approved",
      label: "Candidato aprobado por el Auditor",
      detail: "El último paso del Auditor aprobó este candidato.",
      stage_id: "review",
      attempt: 2,
      recorded_at: "2027-01-01T20:32:00Z",
    },
  };
  render(tab(flaggedReceipt, false, approvedSummary));
  const receiptRegion = within(screen.getByRole("region", { name: "Recibo de verificación" }));
  expect(receiptRegion.getByText("Posible manipulación de tests detectada")).toBeVisible();
  expect(receiptRegion.getByText("Candidato aprobado por el Auditor")).toBeVisible();
  const alert = receiptRegion
    .getByText("Posible manipulación de tests detectada")
    .closest('[role="alert"]') as HTMLElement;
  expect(alert.querySelector("svg[data-tone]")).toHaveAttribute("data-tone", "attention");
  expect(receiptRegion.queryByText(/destructive edit in tests\/test_a\.py/)).toBeNull();
  const toggle = receiptRegion.getByRole("button", { name: "Ver detalle (4)" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);
  expect(receiptRegion.getByText(/destructive edit in tests\/test_a\.py/)).toBeVisible();
});

it("renders pending coverage notes as safe Markdown without raw syntax or HTML", () => {
  const evidence = criterionEvidence({
    pending_coverage: [
      "**Regresión de chat**: validada con prueba aislada `test_chat_guard` y `<img src=x onerror=alert(1)>`.",
    ],
  });
  const { container } = render(tab(receipt, false, null, evidence));
  const region = within(screen.getByRole("region", { name: "Resultados por criterio" }));
  expect(region.getByText("Regresión de chat").tagName).toBe("STRONG");
  expect(region.getByText("test_chat_guard").tagName).toBe("CODE");
  expect(region.queryByText(/\*\*Regresión/)).toBeNull();
  expect(container.querySelector("img[src='x']")).toBeNull();
});

it("renders Base-Red in a separate section from ordinary verification checks", () => {
  render(
    tab({
      ...receipt,
      base_red: {
        mode: "shadow",
        status: "inconclusive",
        base_ref: "main",
        test_files: ["tests/test_shadow.py"],
        command: "pytest -q tests/test_shadow.py",
        base_exit_code: 124,
        candidate_passed: true,
        duration_sec: 5.0,
        reason: "Base-Red execution timed out.",
        error_excerpt: null,
      },
    }),
  );
  const ordinary = within(screen.getByRole("region", { name: "Recibo de verificación" }));
  expect(ordinary.getByText("Superadas")).toBeVisible();
  expect(ordinary.queryByText("No concluyente")).toBeNull();

  const baseRed = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(baseRed.getByText("No concluyente")).toBeVisible();
  expect(baseRed.getByText("tests/test_shadow.py")).toBeVisible();
});

it("omits Base-Red section for historical receipts without base_red", () => {
  render(tab(receipt));
  expect(screen.queryByRole("region", { name: "Base-Red" })).toBeNull();
});

it("distinguishes high_risk human review from technical check failure and shows auditor approval beside tampering only when current", () => {
  const flaggedReceipt: VerificationEvidence = {
    ...receipt,
    risk_level: "high_risk",
    all_checks_passed: true,
    tampering: {
      flagged: true,
      deleted_test_files: [],
      modified_test_files: ["tests/test_api.py"],
      added_skip_markers: [],
      modified_check_configs: [],
      reasons: ["destructive edit in pre-existing test file: tests/test_api.py (-3 lines)"],
    },
    triggered_risk_rules: [
      "max_diff_lines:450>400",
      "test_tampering:destructive edit in pre-existing test file: tests/test_api.py (-3 lines)",
    ],
  };
  const approvedSummary: ApprovalSummary = {
    change_summary: "Añade resumen de aprobación.",
    change_summary_missing: false,
    risk_level: "high_risk",
    risk_label: "Riesgo alto · requiere revisión humana",
    risk_rules: [
      {
        code: "max_diff_lines:450>400",
        label: "Tamaño del diff",
        explanation: "El cambio modifica 450 líneas, por encima del límite de 400.",
      },
    ],
    checks: {
      total: 1,
      passed_count: 1,
      failed_count: 0,
      passed_commands: ["pytest"],
      failed_commands: [],
      summary: "1/1 comprobación superada",
    },
    tampering_flagged: true,
    tampering_audit: {
      status: "approved",
      label: "Candidato aprobado por el Auditor",
      detail: "El último paso del Auditor aprobó este candidato; el aviso permanece visible para tu revisión.",
      stage_id: "code_audit",
      attempt: 1,
      recorded_at: "2026-12-16T10:00:00+00:00",
    },
  };

  const { rerender } = render(tab(flaggedReceipt, false, approvedSummary));

  // Risk section clearly distinguishes human review from technical failure
  const riskRegion = within(screen.getByRole("region", { name: "Riesgo de entrega" }));
  expect(riskRegion.getByText("Riesgo alto · requiere revisión humana")).toBeVisible();
  expect(riskRegion.getByText(/El cambio modifica 450 líneas/)).toBeVisible();

  // Tampering alert stays visible AND shows auditor approval beside it
  const receiptRegion = within(screen.getByRole("region", { name: "Recibo de verificación" }));
  expect(receiptRegion.getByText("Posible manipulación de tests detectada")).toBeVisible();
  expect(receiptRegion.getByText("Candidato aprobado por el Auditor")).toBeVisible();

  // Without favorable auditor verdict, no approval badge appears beside tampering
  rerender(
    tab(flaggedReceipt, false, {
      ...approvedSummary,
      tampering_audit: {
        status: "unavailable",
        label: "Dictamen no disponible",
        detail: "No consta una auditoría independiente posterior a esta verificación.",
        stage_id: null,
        attempt: null,
        recorded_at: null,
      },
    }),
  );
  expect(screen.getByText("Posible manipulación de tests detectada")).toBeVisible();
  expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();

  // When evidence is stale, never show favorable approval as current
  rerender(tab(flaggedReceipt, true, approvedSummary));
  expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();

  // When receipt is historical without candidate_digest, never show favorable approval or green current checks
  rerender(tab({ ...flaggedReceipt, candidate_digest: null }, false, approvedSummary));
  const historicalRegion = within(screen.getByRole("region", { name: "Recibo de verificación" }));
  expect(historicalRegion.getByText("Histórico sin huella")).toBeVisible();
  expect(historicalRegion.queryByText("Superadas")).toBeNull();
  expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();

  // When evidence_stale is missing/unknown, hide both captures and favorable approval
  rerender(tab(flaggedReceipt, "unknown", approvedSummary));
  expect(screen.getAllByText("Vigencia no confirmada").length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText("Vigencia de evidencia no confirmada")).toBeVisible();
  expect(
    within(screen.getByRole("region", { name: "Recibo de verificación" })).queryByText("Superadas"),
  ).toBeNull();
  expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();
  expect(screen.queryByRole("region", { name: "Capturas" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Ampliar/ })).toBeNull();
});

const longTestPath =
  "web/tests/e2e/movil/flujos/una-ruta-muy-larga-para-comprobar-el-envolvente-de-texto.spec.ts";
const revision = "cd".repeat(32);

function criterionEvidence(overrides: Record<string, unknown> = {}) {
  return {
    attempt: 2,
    candidate_digest: revision,
    pending_coverage: ["Falta comprobar el caso sin conexión."],
    validation_issues: ["El criterio CA-3 no cita una prueba."],
    items: [
      {
        checked_digest: revision,
        criterion_id: "CA-1",
        criterion: "El botón de guardar responde en móvil.",
        state: "fail",
        detail: "El botón no responde tras pulsar.",
        test: longTestPath,
        scenario_id: null,
        projects: [
          ["móvil", "FAIL"],
          ["escritorio", "PASS"],
        ],
        pending_coverage: "Pendiente de captura en Android.",
        vehicle_raw: "new-seam-test",
        essential: true,
      },
      {
        checked_digest: revision,
        criterion_id: "CA-2",
        criterion: "El estado se conserva al recargar.",
        state: "pass",
        detail: "La comprobación terminó bien.",
        test: null,
        scenario_id: "escenario-recarga",
        projects: [],
        pending_coverage: "",
        vehicle_raw: "invariant:escenario-recarga",
        essential: false,
      },
    ],
    ...overrides,
  };
}

it("shows criteria compactly with Spanish labels, notes apart and expandable details", () => {
  const evidence = criterionEvidence();
  render(tab(receipt, false, null, evidence));
  const region = within(screen.getByRole("region", { name: "Resultados por criterio" }));

  expect(region.getByText("Problemas de validación")).toBeVisible();
  expect(region.getByText(/no todos implican un rechazo/)).toBeVisible();
  expect(region.getByText("El criterio CA-3 no cita una prueba.")).toBeVisible();
  expect(region.getByText("Notas pendientes")).toBeVisible();
  expect(region.getByText("Falta comprobar el caso sin conexión.")).toBeVisible();
  expect(region.getByText(/Un resultado superado no demuestra por sí solo/)).toBeVisible();
  expect(region.queryByText("Sin criterios en el contrato.")).toBeNull();

  const rows = within(region.getByRole("list", { name: "Criterios de la orden" })).getAllByRole(
    "listitem",
  );
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("El botón de guardar responde en móvil.");

  const failed = region.getByRole("button", {
    name: /El botón de guardar responde en móvil/,
  });
  expect(failed).toHaveAccessibleName(/Fallo/);
  expect(failed).toHaveAttribute("aria-expanded", "false");
  expect(failed.className).toContain("focus-visible:outline");
  expect(failed.querySelector("svg[data-tone]")).toHaveAttribute("data-tone", "fail");
  expect(region.queryByText("El botón no responde tras pulsar.")).toBeNull();

  fireEvent.click(failed);
  expect(failed).toHaveAttribute("aria-expanded", "true");
  expect(region.getByText("El botón no responde tras pulsar.")).toBeVisible();
  expect(region.getByText(longTestPath)).toBeVisible();
  expect(region.getByText(longTestPath).className).toContain("wrap-anywhere");
  expect(region.getByText("Intento").closest("div")).toHaveTextContent("Intento2");
  expect(region.getByText(revision)).toBeVisible();
  expect(region.getByText("móvil: Fallo")).toBeVisible();
  expect(region.getByText("escritorio: Superado")).toBeVisible();
  expect(region.getByText("Pendiente de captura en Android.")).toBeVisible();
  expect(region.getByText("new-seam-test")).toBeVisible();
  expect(region.getByText("Sí")).toBeVisible();
  expect(region.queryByRole("table")).toBeNull();

  const passed = region.getByRole("button", { name: /El estado se conserva al recargar/ });
  expect(passed).toHaveAccessibleName(/Superado/);
  expect(passed.querySelector("svg[data-tone]")).toHaveAttribute("data-tone", "pass");
  fireEvent.click(passed);
  expect(region.getByText("escenario-recarga")).toBeVisible();
  expect(region.getByText("invariant:escenario-recarga")).toBeVisible();
  expect(region.getByText("No")).toBeVisible();
});

it("distinguishes zero criteria from notes and validation issues", () => {
  render(
    tab(
      receipt,
      false,
      null,
      criterionEvidence({
        pending_coverage: ["Nota sin criterios."],
        rejected_ids: ["CA-4"],
        validation_issues: ["Aviso de validación, no un rechazo."],
        items: [],
      }),
    ),
  );
  const region = within(screen.getByRole("region", { name: "Resultados por criterio" }));
  expect(region.getByText("Sin criterios en el contrato.")).toBeVisible();
  expect(region.getByText(/Criterios rechazados · CA-4/)).toBeVisible();
  expect(region.getByText("Nota sin criterios.")).toBeVisible();
  expect(region.getByText("Aviso de validación, no un rechazo.")).toBeVisible();
  expect(region.queryByText(/Sin datos históricos/)).toBeNull();
  expect(region.queryByRole("list", { name: "Criterios de la orden" })).toBeNull();
});

it("explains missing criterion data only when a historical receipt exists", () => {
  const { rerender } = render(tab(receipt, false, null));
  expect(screen.getByText(/Sin datos históricos por criterio/)).toBeVisible();

  rerender(tab(receipt, false, null, null));
  expect(screen.getByText(/Sin datos históricos por criterio/)).toBeVisible();

  rerender(tab(null, false, null));
  expect(screen.queryByRole("region", { name: "Resultados por criterio" })).toBeNull();
  expect(screen.getByText("Esta tarea aún no tiene evidencias visuales")).toBeVisible();
});

it("never paints a passing criterion green when validity is stale, unknown or historical", () => {
  const evidence = criterionEvidence();
  const { rerender } = render(tab(receipt, false, null, evidence));
  const tone = () =>
    screen
      .getByRole("button", { name: /El estado se conserva al recargar/ })
      .querySelector("svg[data-tone]")
      ?.getAttribute("data-tone");
  expect(tone()).toBe("pass");
  expect(screen.getByRole("button", { name: /El estado se conserva al recargar/ })).toHaveAccessibleName(
    /Superado/,
  );

  rerender(tab(receipt, false, null, { ...evidence, candidate_digest: "af".repeat(32) }));
  expect(screen.queryByRole("button", { name: /Superado/ })).toBeNull();
  rerender(tab(receipt, true, null, evidence));
  expect(tone()).toBe("idle");
  expect(screen.queryByRole("button", { name: /Superado/ })).toBeNull();

  rerender(tab(receipt, "unknown", null, evidence));
  expect(tone()).toBe("idle");
  expect(screen.queryByRole("button", { name: /Superado/ })).toBeNull();

  rerender(tab({ ...receipt, candidate_digest: null }, false, null, evidence));
  expect(tone()).toBe("idle");
  expect(screen.queryByRole("button", { name: /Superado/ })).toBeNull();
});

it.each([
  ["pass", "Superado"],
  ["captured", "Captura acreditada · revisión visual pendiente"],
  ["fail", "Fallo"],
  ["error", "Error"],
  ["skipped", "Omitido"],
  ["absent", "Ausente"],
  ["expired", "Caducado"],
  ["duplicate", "Duplicado"],
  ["incoherent", "Incoherente"],
  ["pending", "Pendiente"],
  ["inventado", "Desconocido"],
] as const)("labels state %s in Spanish as %s", (state, label) => {
  const base = criterionEvidence();
  render(
    tab(receipt, false, null, {
      ...base,
      items: [{ ...base.items[0], state }],
    }),
  );
  const button = screen.getByRole("button", { name: /El botón de guardar responde en móvil/ });
  expect(button).toHaveAccessibleName(new RegExp(label));
});

it("distinguishes captured visual evidence from passed and guards uncertain validity", () => {
  const evidence = criterionEvidence({
    items: [
      {
        checked_digest: revision,
        criterion_id: "CA-1",
        criterion: "La vista contractual está acreditada.",
        state: "captured",
        detail: "",
        test: null,
        scenario_id: null,
        projects: [],
        pending_coverage: "",
        vehicle_raw: "visual-check",
        essential: true,
      },
    ],
  });
  const { rerender } = render(tab(receipt, false, null, evidence));
  const button = screen.getByRole("button", { name: /La vista contractual está acreditada/ });
  expect(button).toHaveAccessibleName(/Captura acreditada · revisión visual pendiente/);
  expect(button).not.toHaveAccessibleName(/Superado/);
  expect(button.querySelector("svg[data-tone]")).toHaveAttribute("data-tone", "attention");

  rerender(tab(receipt, false, null, { ...evidence, candidate_digest: "af".repeat(32) }));
  expect(button).toHaveAccessibleName(/Sin vigencia confirmada/);
  expect(button).not.toHaveAccessibleName(/Captura acreditada/);

  rerender(tab(receipt, true, null, evidence));
  expect(button).toHaveAccessibleName(/Sin vigencia confirmada/);
  expect(button.querySelector("svg[data-tone]")).toHaveAttribute("data-tone", "idle");

  rerender(tab(receipt, "unknown", null, evidence));
  expect(button).toHaveAccessibleName(/Sin vigencia confirmada/);

  rerender(tab({ ...receipt, attempt: 3 }, false, null, evidence));
  expect(button).toHaveAccessibleName(/Sin vigencia confirmada/);
  expect(button).not.toHaveAccessibleName(/Captura acreditada/);

  rerender(tab({ ...receipt, candidate_digest: null }, false, null, evidence));
  expect(button).toHaveAccessibleName(/Sin vigencia confirmada/);
});

it("highlights absent visual slugs only for current valid evidence", () => {
  const { rerender } = render(
    tab({ ...receipt, missing_captures: ["vista-pendiente"] }),
  );
  const notice = screen.getByText(/Falta la captura/).closest("[role='status']") as HTMLElement;
  expect(notice).toHaveTextContent("vista-pendiente");

  rerender(tab({ ...receipt, missing_captures: ["vista-pendiente"] }, true));
  expect(screen.queryByText(/Falta la captura/)).toBeNull();

  rerender(
    tab({ ...receipt, candidate_digest: null, missing_captures: ["vista-pendiente"] }, false),
  );
  expect(screen.queryByText(/Falta la captura/)).toBeNull();

  rerender(tab({ ...receipt, missing_captures: ["vista-pendiente"] }, "unknown"));
  expect(screen.queryByText(/Falta la captura/)).toBeNull();
});
