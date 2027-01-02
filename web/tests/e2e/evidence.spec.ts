import { createHash } from "node:crypto";
import { expect, test } from "@playwright/test";
import taskFailed from "../fixtures/api/task-failed.json" with { type: "json" };
import taskCompleted from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const ONE_BY_ONE_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

// Single 16×16 VP9 frame. Invalid video bytes would exercise the error state.
const ONE_FRAME_WEBM = Buffer.from(
  "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwH/////////EU2bdKtNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHLTbuMU6uEElTDZ1OsggEc7AEAAAAAAABoAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmpSrXsYMPQkBNgIxMYXZmNjEuMS4xMDBXQYxMYXZmNjEuMS4xMDAWVK5rzK4BAAAAAAAAQ9eBAXPFiBqPfmExeCwLnIEAIrWcg3VuZIiBAIaFVl9WUDmDgQEj44OEAmJaAOCUsIEQuoEQmoECVbCIVbeBAlW4gQISVMNn2nNzn2PAgGfImUWjh0VOQ09ERVJEh4xMYXZmNjEuMS4xMDBzc7VjwItjxYgaj35hMXgsC2fIpEWjh0VOQ09ERVJEh5dMYXZjNjEuMy4xMDAgbGlidnB4LXZwOR9DtnVAleeBAKNAj4EAAICCSYNCAADwAPYIOCQcGEoAACAgAHuF9///6pgU/h48z+JhkCNR0RTw3QaooZTKXzv9rsatNPbSZh6pUSsf2dZAQYlpkSJ+tJhbf1uKIZevbYPgYWNroiLBQBguBUouoCOB13l8YuDtSb+hMdwOB2jq4f1xrmSplok+SMzlCFJIq7n2JJIeO5pWTJwA",
  "base64",
);
const imageDigest = createHash("sha256").update(ONE_BY_ONE_PNG).digest("hex");
const videoDigest = createHash("sha256").update(ONE_FRAME_WEBM).digest("hex");
const mediaPath = "/api/tasks/task-completed-004/artifacts";
const imageUrl = `${mediaPath}/home-mobile.png?v=${imageDigest}`;
const videoUrl = `${mediaPath}/demo.webm?v=${videoDigest}`;

test.describe("Evidence subtab", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`renders verification receipt, lazy image viewer & Range 206 video in ${theme}`, async ({
      page,
    }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      const api = await mockApi(page, {
        "GET /api/tasks/task-completed-004": {
          body: {
            ...taskCompleted,
            artifacts: [{ path: "not-in-receipt.png", kind: "screenshot" }],
            verification_evidence: {
              ...taskCompleted.verification_evidence,
              candidate_digest: "ab".repeat(32),
              attempt: 2,
              artifacts: [
                {
                  ...taskCompleted.verification_evidence.artifacts[0],
                  sha256: imageDigest,
                  build_digest: "de".repeat(32),
                  size_bytes: ONE_BY_ONE_PNG.length,
                },
                {
                  path: "demo.webm",
                  kind: "video",
                  mime_type: "video/webm",
                  sha256: videoDigest,
                  size_bytes: ONE_FRAME_WEBM.length,
                  diagnostic: true,
                },
              ],
            },
          },
        },
      });

      let rangeRequested = false;
      await page.route("**/api/tasks/task-completed-004/artifacts/*", async (route) => {
        const url = new URL(route.request().url());
        if (url.pathname + url.search === imageUrl) {
          await route.fulfill({
            status: 200,
            headers: { "content-type": "image/png" },
            body: ONE_BY_ONE_PNG,
          });
          return;
        }
        if (url.pathname + url.search === videoUrl) {
          const hasRange = Boolean(route.request().headers()["range"]);
          rangeRequested ||= hasRange;
          await route.fulfill({
            status: hasRange ? 206 : 200,
            headers: {
              "content-type": "video/webm",
              "accept-ranges": "bytes",
              ...(hasRange
                ? { "content-range": `bytes 0-${ONE_FRAME_WEBM.length - 1}/${ONE_FRAME_WEBM.length}` }
                : {}),
            },
            body: ONE_FRAME_WEBM,
          });
          return;
        }
        await route.fulfill({ status: 404, body: "Not found" });
      });

      const guard = attachConsoleGuard(page);
      await page.goto("/tasks/task-completed-004/evidence");

      // Verification receipt
      await expect(page.getByRole("heading", { level: 2, name: /Recibo de verificación/ })).toBeVisible();
      await expect(page.getByText("pytest")).toBeVisible();
      await expect(page.getByText("ruff check")).toBeVisible();
      await expect(page.getByRole("heading", { name: "Aceptación funcional" })).toHaveCount(0);

      // Image thumbnail + fullscreen viewer open/close
      const thumbImg = page.locator('img[alt="home-mobile.png"]');
      await expect(thumbImg).toHaveAttribute("loading", "lazy");
      await expect(thumbImg).toHaveAttribute("src", imageUrl);
      await expect(page.getByText("Intento 2")).toBeVisible();
      await expect(page.getByText("Fuentes abababababab")).toBeVisible();
      await expect(page.getByText("Build dededededede")).toBeVisible();
      await expect(page.getByText("Diagnóstico")).toBeVisible();
      await expect(page.getByAltText("not-in-receipt.png")).toHaveCount(0);
      await page.getByRole("button", { name: "Ampliar home-mobile.png" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog).toBeVisible();
      const full = dialog.getByAltText("home-mobile.png");
      await expect(full).toHaveAttribute("src", imageUrl);
      await expect(full).toHaveJSProperty("naturalWidth", 1);
      await page.keyboard.press("Escape");
      await expect(dialog).toHaveCount(0);

      // Video element with playsInline and Range 206 source
      const video = page.locator("video");
      await expect(video).toBeVisible();
      await expect(video).toHaveAttribute("playsinline", "");
      await expect(video).toHaveAttribute("src", videoUrl);
      await expect(video).toHaveJSProperty("videoWidth", 16);
      expect(rangeRequested).toBe(true);
      expect(api.requests.some(({ pathname }) => pathname === mediaPath)).toBe(false);

      await expectHealthyView(page, `evidence-populated-${theme}`, guard);
    });
  }

  test("separates checks, shadow acceptance and delivery risk when artifacts fail", async ({ page }) => {
    const candidate = "ba".repeat(32);
    const criterion = "La configuración se lee desde el destino acordado.";
    await mockApi(page, {
      "GET /api/tasks/task-completed-004": {
        body: {
          ...taskCompleted,
          verification_evidence: {
            ...taskCompleted.verification_evidence,
            acceptance: {
              mode: "shadow",
              status: "fail",
              fingerprint: "a1".repeat(32),
              candidate,
              results: [
                {
                  id: "leer-configuracion-del-destino-" + "x".repeat(64),
                  criterion,
                  status: "fail",
                  duration_sec: 1.25,
                  reason: "El valor observado difiere del esperado.",
                },
              ],
            },
          },
        },
      },
      "GET /api/tasks/task-completed-004/artifacts/home-mobile.png": {
        status: 500,
        body: { detail: "No se pudo acceder al almacén de artefactos." },
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/tasks/task-completed-004/evidence");

    const checks = page.getByRole("region", { name: "Recibo de verificación" });
    const acceptance = page.getByRole("region", { name: "Aceptación funcional" });
    const delivery = page.getByRole("region", { name: "Riesgo de entrega" });
    await expect(checks.getByText("pytest")).toBeVisible();
    await expect(acceptance.getByText("Modo observación")).toBeVisible();
    await expect(acceptance.getByText(/sin afectar la decisión de entrega/)).toBeVisible();
    const scenario = acceptance.getByRole("listitem").filter({ hasText: criterion });
    await expect(scenario.getByText("Incumple")).toBeVisible();
    await expect(scenario.getByText("El valor observado difiere del esperado.")).toBeVisible();
    await expect(scenario.getByText("1,25 s")).toBeVisible();
    await expect(delivery.getByText("Riesgo bajo")).toBeVisible();
    await expect(checks.getByText("Histórico sin huella")).toBeVisible();
    await expect(
      page.getByRole("region", { name: "Capturas" }).getByText("Histórico sin huella"),
    ).toBeVisible();
    await expect(page.getByRole("alert")).toContainText("Archivo no disponible");
    await page.route("**/artifacts/home-mobile.png", (route) =>
      route.fulfill({ contentType: "image/png", body: ONE_BY_ONE_PNG }),
    );
    await page.getByRole("button", { name: "Reintentar" }).click();
    await expect(page.getByAltText("home-mobile.png")).toHaveJSProperty("naturalWidth", 1);

    const trace = acceptance.getByRole("button", { name: "Huellas de verificación" });
    await expect(trace).toHaveAttribute("aria-expanded", "false");
    await trace.click();
    await expect(acceptance.getByText(candidate)).toBeVisible();
    const snapshot = await expectHealthyView(page, "evidence-acceptance", guard);
    expect(snapshot).toContain('heading "Aceptación funcional" [level=2]');
    expect(snapshot).toContain('list "Escenarios de aceptación"');
  });

  test("hides stale media even if the receipt and task list the file", async ({ page }) => {
    const api = await mockApi(page, {
      "GET /api/tasks/task-completed-004": {
        body: { ...taskCompleted, evidence_stale: true },
      },
    });
    const guard = attachConsoleGuard(page);
    await page.goto("/tasks/task-completed-004/evidence");
    await expect(page.getByRole("alert")).toContainText("Evidencia desactualizada");
    await expect(page.getByText("pytest")).toBeVisible();
    await expect(page.getByText("Histórico", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: /Ampliar/ })).toHaveCount(0);
    expect(api.requests.some(({ pathname }) => pathname.startsWith(mediaPath))).toBe(false);
    await expectHealthyView(page, "evidence-stale", guard);
  });

  test("handles Loading, Error 500 -> Retry, and Empty state", async ({ page }) => {
    let failDetail = true;
    await mockApi(page, {
      "GET /api/tasks/task-failed-005": () => {
        if (failDetail) {
          return { status: 500, delayMs: 120, body: { detail: "Task unreachable" } };
        }
        return { body: taskFailed };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/tasks/task-failed-005/evidence");

    await expect(page.getByRole("status", { name: /Cargando detalle de tarea/ })).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "Task unreachable" })).toBeVisible();

    failDetail = false;
    await page.getByRole("button", { name: "Reintentar" }).click();
    await expect(page.getByText("Esta tarea aún no tiene evidencias visuales")).toBeVisible();
    await expectHealthyView(page, "evidence-empty", guard);
  });
});

test("criterion details distinguish a mobile failure from desktop and require a working interaction", async ({ page }) => {
  const digest = "ae".repeat(32);
  const target = "web/tests/e2e/" + "filtro".repeat(24) + ".spec.ts::Ocultar";
  await mockApi(page, {
    "GET /api/tasks/task-completed-004": {
      body: {
        ...taskCompleted,
        evidence_stale: false,
        verification_evidence: { ...taskCompleted.verification_evidence, artifacts: [], candidate_digest: digest, attempt: 2 },
        criterion_evidence: {
          candidate_digest: digest, attempt: 2, validation_issues: [], pending_coverage: [],
          items: [{
            checked_digest: digest, criterion_id: "CA-2", criterion: "Ocultar el proyecto", essential: true,
            state: "fail", detail: "", vehicle_raw: "existing-test",
            test: target, scenario_id: null, pending_coverage: "",
            projects: [["desktop", "PASS"], ["mobile", "FAIL"]],
          }],
        },
      },
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto("/tasks/task-completed-004/evidence");
  const button = page.getByRole("button", { name: /Ocultar el proyecto/ });
  await expect(button).toHaveAttribute("aria-expanded", "false");
  const result = page.getByText(target, { exact: true });
  await expect(result).not.toBeVisible();
  // Interrupt one click before React receives it. Static receipt text cannot pass the test.
  await button.evaluate((node) => node.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopImmediatePropagation();
  }, { capture: true, once: true }));
  await button.click();
  await expect(button).toHaveAttribute("aria-expanded", "false");
  await expect(result).not.toBeVisible();
  await button.click();
  await expect(button).toHaveAttribute("aria-expanded", "true");
  await expect(result).toBeVisible();
  const tree = await expectHealthyView(page, "criterion-interaction", guard);
  expect(tree).toContain("desktop: Superado · mobile: Fallo");
  await button.press("Enter");
  await expect(result).not.toBeVisible();
  expect(guard.errors).toEqual([]);
});

test("shows captured and absent visual evidence with the missing slug before a passed control", async ({ page }) => {
  const digest = "be".repeat(32);
  const capturedCriterion = "La vista acreditada conserva su cabecera.";
  const absentCriterion = "La vista pendiente muestra el resumen.";
  const controlCriterion = "La prueba de control supera la verificación.";
  await mockApi(page, {
    "GET /api/tasks/task-completed-004": {
      body: {
        ...taskCompleted,
        evidence_stale: false,
        task: {
          ...taskCompleted.task,
          title: "Evidencia contractual visual",
        },
        verification_evidence: {
          ...taskCompleted.verification_evidence,
          candidate_digest: digest,
          attempt: 3,
          all_checks_passed: true,
          check_outcome: "passed",
          artifacts: [],
          captured_labels: ["vista-acreditada"],
          missing_captures: ["vista-pendiente"],
        },
        criterion_evidence: {
          attempt: 3,
          candidate_digest: digest,
          pending_coverage: [],
          validation_issues: [],
          items: [
            {
              checked_digest: digest,
              criterion_id: "CA-1",
              criterion: capturedCriterion,
              state: "captured",
              detail: "",
              test: null,
              scenario_id: null,
              projects: [],
              pending_coverage: "",
              vehicle_raw: "visual-check",
              essential: true,
            },
            {
              checked_digest: null,
              criterion_id: "CA-2",
              criterion: absentCriterion,
              state: "absent",
              detail: "Faltan capturas: vista-pendiente",
              test: null,
              scenario_id: null,
              projects: [],
              pending_coverage: "",
              vehicle_raw: "visual-check",
              essential: true,
            },
            {
              checked_digest: digest,
              criterion_id: "CA-3",
              criterion: controlCriterion,
              state: "pass",
              detail: "",
              test: "web/tests/e2e/evidence.spec.ts::control",
              scenario_id: null,
              projects: [],
              pending_coverage: "",
              vehicle_raw: "new-seam-test",
              essential: true,
            },
          ],
        },
      },
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto("/tasks/task-completed-004/evidence");

  const capturedButton = page.getByRole("button", { name: new RegExp(capturedCriterion) });
  const absentButton = page.getByRole("button", { name: new RegExp(absentCriterion) });
  const controlButton = page.getByRole("button", { name: new RegExp(controlCriterion) });
  await expect(capturedButton).toContainText("Captura acreditada · revisión visual pendiente");
  await expect(capturedButton).not.toContainText("Superado");
  await expect(absentButton).not.toContainText("Superado");
  await expect(page.getByText(/Falta la captura/)).toContainText("vista-pendiente");

  // HTTP/projection order keeps captured before the passed test control.
  const rows = page.getByRole("list", { name: "Criterios de la orden" }).getByRole("listitem");
  await expect(rows.nth(0)).toContainText(capturedCriterion);
  await expect(rows.nth(1)).toContainText(absentCriterion);
  await expect(rows.nth(2)).toContainText(controlCriterion);
  await expect(controlButton).toContainText("Superado");

  await absentButton.click();
  await expect(absentButton).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByText("Faltan capturas: vista-pendiente")).toBeVisible();
  await expect(absentButton).toContainText("Ausente");

  await capturedButton.scrollIntoViewIfNeeded();
  await expect(capturedButton).toBeInViewport();
  await expect(absentButton).toBeInViewport();
  await captureMobileEvidence(page, "evidencia-visual");
  const snapshot = await expectHealthyView(page, "evidence-visual", guard);
  expect(snapshot).toContain("Captura acreditada · revisión visual pendiente");
  expect(snapshot).toContain("vista-pendiente");
});
