import { expect, test } from "@playwright/test";
import taskCompleted from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const ONE_BY_ONE_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

const DUMMY_MP4_BYTES = Buffer.alloc(128, 0);

test.describe("Evidence subtab", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`renders verification receipt, lazy image viewer & Range 206 video in ${theme}`, async ({
      page,
    }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      await mockApi(page, {
        "GET /api/tasks/task-completed-004/artifacts": {
          status: 200,
          body: {
            task_id: "task-completed-004",
            artifacts: [
              {
                path: "home-mobile.png",
                kind: "screenshot",
                mime_type: "image/png",
                size_bytes: ONE_BY_ONE_PNG.length,
              },
              {
                path: "demo.mp4",
                kind: "video",
                mime_type: "video/mp4",
                size_bytes: DUMMY_MP4_BYTES.length,
              },
            ],
          },
        },
      });

      await page.route("**/api/tasks/task-completed-004/artifacts/*", async (route) => {
        const url = new URL(route.request().url());
        if (url.pathname.endsWith("/home-mobile.png")) {
          await route.fulfill({
            status: 200,
            headers: { "content-type": "image/png" },
            body: ONE_BY_ONE_PNG,
          });
          return;
        }
        if (url.pathname.endsWith("/demo.mp4")) {
          const hasRange = Boolean(route.request().headers()["range"]);
          await route.fulfill({
            status: hasRange ? 206 : 200,
            headers: {
              "content-type": "video/mp4",
              "accept-ranges": "bytes",
              ...(hasRange
                ? { "content-range": `bytes 0-${DUMMY_MP4_BYTES.length - 1}/${DUMMY_MP4_BYTES.length}` }
                : {}),
            },
            body: DUMMY_MP4_BYTES,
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
      await page.getByRole("button", { name: "Ampliar home-mobile.png" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog).toBeVisible();
      await expect(dialog.locator('img[alt="home-mobile.png"]')).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(dialog).toHaveCount(0);

      // Video element with playsInline and Range 206 source
      const video = page.locator("video");
      await expect(video).toBeVisible();
      await expect(video).toHaveAttribute("playsinline", "");
      await expect(video).toHaveAttribute("src", "/api/tasks/task-completed-004/artifacts/demo.mp4");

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
      "GET /api/tasks/task-completed-004/artifacts": {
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
    await expect(page.getByRole("alert").getByText("No se pudieron cargar los archivos de evidencia")).toBeVisible();

    const trace = acceptance.getByRole("button", { name: "Huellas de verificación" });
    await expect(trace).toHaveAttribute("aria-expanded", "false");
    await trace.click();
    await expect(acceptance.getByText(candidate)).toBeVisible();
    const snapshot = await expectHealthyView(page, "evidence-acceptance", guard);
    expect(snapshot).toContain('heading "Aceptación funcional" [level=2]');
    expect(snapshot).toContain('list "Escenarios de aceptación"');
  });

  test("handles Loading, Error 500 -> Retry, and Empty state", async ({ page }) => {
    let failArtifacts = true;
    await mockApi(page, {
      "GET /api/tasks/task-failed-005/artifacts": () => {
        if (failArtifacts) {
          return { status: 500, delayMs: 120, body: { detail: "Artifacts unreachable" } };
        }
        return { status: 200, body: { task_id: "task-failed-005", artifacts: [] } };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/tasks/task-failed-005/evidence");

    await expect(page.getByRole("status", { name: /Cargando evidencias/ })).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "Artifacts unreachable" })).toBeVisible();

    failArtifacts = false;
    await page.getByRole("button", { name: "Reintentar" }).click();
    await expect(page.getByText("Esta tarea aún no tiene evidencias visuales")).toBeVisible();
    await expectHealthyView(page, "evidence-empty", guard);
  });
});
