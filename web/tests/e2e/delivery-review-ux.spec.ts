import { expect, test, type Page } from "@playwright/test";
import {
  attachConsoleGuard,
  captureMobileEvidence,
  expectHealthyView,
} from "./helpers/agentEyes";
import {
  DELIVERY_PR_URL,
  DELIVERY_REVIEW_DETAIL,
  DELIVERY_TASK_ID,
  mockDeliveryReviewTask,
} from "./helpers/deliveryReviewFixture";

const CONSOLIDATE_SUMMARY =
  DELIVERY_REVIEW_DETAIL.step_runs.find((run) => run.stage_id === "consolidate")?.summary ?? "";

async function openDeliveryReview(page: Page, subtab: "thread" | "evidence" | "diff") {
  await mockDeliveryReviewTask(page);
  const detail = {
    ...DELIVERY_REVIEW_DETAIL,
    approval_summary: {
      ...DELIVERY_REVIEW_DETAIL.approval_summary,
      change_summary: CONSOLIDATE_SUMMARY,
    },
  };
  // The fixture keeps the raw legacy summary; the corrected backend returns the
  // consolidation stage text. Override only the task detail payload for this spec.
  await page.route(
    (url) => url.pathname === `/api/tasks/${DELIVERY_TASK_ID}`,
    async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({ status: 200, json: detail });
        return;
      }
      await route.fallback();
    },
  );
  await page.goto(`/tasks/${DELIVERY_TASK_ID}/${subtab}`);
}

test("Hilo resume la entrega, enlaza la PR, estructura AUDIT_V1 y pliega ruido interno", async ({
  page,
}) => {
  const guard = attachConsoleGuard(page);
  await openDeliveryReview(page, "thread");

  const delivery = page.getByRole("region", { name: "Resumen de entrega" });
  await expect(delivery).toBeVisible();
  await expect(delivery.getByText(CONSOLIDATE_SUMMARY)).toBeVisible();
  await expect(delivery.getByText(CONSOLIDATE_SUMMARY)).not.toContainText("Risk:");
  await expect(delivery.getByText("6/6 comprobaciones superadas")).toBeVisible();
  await expect(delivery.getByText("Candidato aprobado por el Auditor")).toBeVisible();
  await expect(delivery.getByRole("link", { name: "PR #12" })).toHaveAttribute(
    "href",
    DELIVERY_PR_URL,
  );
  await expect(delivery.getByRole("link", { name: "Evidencias" })).toBeVisible();
  await expect(delivery.getByRole("link", { name: "Diff" })).toBeVisible();

  const headerPrLink = page.getByRole("link", { name: "PR #12" }).first();
  await expect(headerPrLink).toHaveAttribute("href", DELIVERY_PR_URL);
  await expect(headerPrLink).toHaveAttribute("target", "_blank");
  await expect(headerPrLink).toHaveAttribute("rel", "noopener noreferrer");

  // Long context brief starts collapsed.
  const contextToggle = page.getByRole("button", { name: "Ver contexto del encargo" });
  await expect(contextToggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("heading", { name: "Objetivo del encargo" })).toHaveCount(0);
  await contextToggle.click();
  await expect(contextToggle).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("heading", { name: "Objetivo del encargo" })).toBeVisible();

  // Main history is focused; internal telemetry and superseded retries are collapsed.
  const mainHistory = page.getByRole("list", { name: "Historial de etapas" });
  await expect(mainHistory.locator("li")).toHaveCount(7);
  const internalToggle = page.getByRole("button", { name: "Actividad interna (9)" });
  await expect(internalToggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByText("level=high_risk rules=16")).toHaveCount(0);
  await internalToggle.click();
  await expect(page.getByText("level=high_risk rules=16")).toBeVisible();

  const retriesToggle = page.getByRole("button", {
    name: "Reintentos anteriores superados (5)",
  });
  await expect(retriesToggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByText("Comprobación fallida")).toHaveCount(0);
  await retriesToggle.click();
  await expect(page.getByText("Comprobación fallida").first()).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Reintentos anteriores superados" }).getByRole("button", {
      name: "Ver detalle completo",
    }).first(),
  ).toBeVisible();

  // AUDIT_V1 renders structured and keeps the raw original one tap away.
  const reviewRow = mainHistory.locator("li").filter({ hasText: "review" });
  await expect(reviewRow).toHaveCount(1);
  await reviewRow.getByRole("button", { name: "Ver detalle completo" }).click();
  const detail = reviewRow.getByRole("region", { name: "Detalle completo de la etapa" });
  await expect(detail.getByText("Veredicto")).toBeVisible();
  await expect(detail.getByText("APPROVED", { exact: true })).toBeVisible();
  await expect(detail.getByText("Bloqueantes 0")).toBeVisible();
  await expect(detail.getByText("Verificados 3")).toBeVisible();
  await expect(detail.getByText("Sugerencias 3")).toBeVisible();
  await expect(detail.getByText("budget-limit-default-10", { exact: true })).toBeVisible();
  await expect(detail.getByText("Separar el helper de serialización del presupuesto en un módulo puro reutilizable.")).toBeVisible();
  await expect(detail.getByText(/"blockers":\[\]/)).toHaveCount(0);

  await reviewRow.getByRole("button", { name: "Ver texto original" }).click();
  const rawBlock = detail.locator("pre");
  await expect(rawBlock).toBeVisible();
  await expect(rawBlock).toContainText('"blockers":[]');

  const snapshot = await expectHealthyView(page, "delivery-review-thread", guard);
  expect(snapshot).toContain("Resumen de entrega");
  expect(snapshot).toContain("Reintentos anteriores superados");
  await captureMobileEvidence(page, "delivery-review-thread");
});

test("Evidencias prioriza capturas, agrupa test_tampering y renderiza notas en Markdown", async ({
  page,
}) => {
  const guard = attachConsoleGuard(page);
  await openDeliveryReview(page, "evidence");

  await expect(page.getByRole("region", { name: "Capturas" })).toBeVisible();
  await expect(page.getByAltText("feature-mobile.png")).toBeVisible();
  const capturesBeforeReceipt = await page.evaluate(() => {
    const captures = document.querySelector('[aria-labelledby="evidence-images-heading"]');
    const receipt = document.querySelector('[aria-labelledby="evidence-receipt-heading"]');
    if (!captures || !receipt) return false;
    return Boolean(
      captures.compareDocumentPosition(receipt) & Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });
  expect(capturesBeforeReceipt).toBe(true);

  const receipt = page.getByRole("region", { name: "Recibo de verificación" });
  await expect(receipt.getByText("Posible manipulación de tests detectada")).toBeVisible();
  await expect(receipt.getByText("Candidato aprobado por el Auditor")).toBeVisible();
  const alert = page
    .getByRole("alert")
    .filter({ hasText: "Posible manipulación de tests detectada" });
  await expect(alert.locator('svg[data-tone="attention"]').first()).toBeVisible();
  const reasonsToggle = receipt.getByRole("button", { name: "Ver detalle (14)" });
  await expect(reasonsToggle).toHaveAttribute("aria-expanded", "false");
  await expect(
    receipt.getByText(/destructive edit in pre-existing test file: tests\/test_budget_case_01\.py/),
  ).toHaveCount(0);
  await reasonsToggle.click();
  await expect(
    receipt.getByText(/destructive edit in pre-existing test file: tests\/test_budget_case_01\.py/),
  ).toBeVisible();

  const risk = page.getByRole("region", { name: "Riesgo de entrega" });
  await expect(
    risk.getByText("El cambio modifica 1896 líneas, por encima del límite de 400."),
  ).toBeVisible();
  const tamperingExplanation =
    "Edición destructiva en prueba preexistente: destructive edit in pre-existing test file: tests/test_budget_case_01.py (-1 lines).";
  await expect(risk.getByText(tamperingExplanation)).toHaveCount(0);
  const rulesToggle = risk.getByRole("button", { name: "Ver detalle (14)" });
  await expect(rulesToggle).toHaveAttribute("aria-expanded", "false");
  await rulesToggle.click();
  await expect(risk.getByText(tamperingExplanation)).toBeVisible();

  const criteria = page.getByRole("region", { name: "Resultados por criterio" });
  const strongNote = criteria.getByText("Regresión de chat");
  await expect(strongNote).toBeVisible();
  expect(await strongNote.evaluate((node) => node.tagName)).toBe("STRONG");
  const codeNote = criteria.getByText("test_chat_guard");
  expect(await codeNote.evaluate((node) => node.tagName)).toBe("CODE");
  await expect(criteria.getByText(/\*\*Regresión de chat\*\*/)).toHaveCount(0);

  const snapshot = await expectHealthyView(page, "delivery-review-evidence", guard);
  expect(snapshot).toContain('heading "Resultados por criterio"');
  await captureMobileEvidence(page, "delivery-review-evidence");
});

test("Diff agrupa por categoría y pliega pruebas y documentación en diffs grandes", async ({
  page,
}) => {
  const guard = attachConsoleGuard(page);
  await openDeliveryReview(page, "diff");

  await expect(
    page.getByRole("heading", { level: 2, name: /Archivos modificados/ }),
  ).toBeVisible();

  const codeGroup = page.getByRole("button", { name: /Código de producto/ });
  const testsGroup = page.getByRole("button", { name: /Pruebas/ });
  const docsGroup = page.getByRole("button", { name: /Documentación y specs/ });
  await expect(codeGroup).toHaveAttribute("aria-expanded", "true");
  await expect(testsGroup).toHaveAttribute("aria-expanded", "false");
  await expect(docsGroup).toHaveAttribute("aria-expanded", "false");
  await expect(codeGroup).toContainText("6");
  await expect(testsGroup).toContainText("8");
  await expect(docsGroup).toContainText("4");
  await expect(codeGroup).toContainText("+");
  await expect(codeGroup).toContainText("−");

  await expect(page.getByRole("button", { name: /budget\.py/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /test_budget_case_01\.py/ })).toHaveCount(0);

  await testsGroup.click();
  await expect(testsGroup).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("button", { name: /test_budget_case_01\.py/ })).toBeVisible();

  await docsGroup.click();
  await expect(docsGroup).toHaveAttribute("aria-expanded", "true");
  await expect(
    page.getByRole("button", { name: /call-budget\.md/ }),
  ).toBeVisible();

  const snapshot = await expectHealthyView(page, "delivery-review-diff", guard);
  expect(snapshot).toContain("Código de producto");
  expect(snapshot).toContain("Documentación y specs");
});
