import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const META_FIXTURE = JSON.parse(
  fs.readFileSync(path.resolve(process.cwd(), "tests", "fixtures", "api", "meta.json"), "utf8"),
) as {
  effective_settings: {
    active_preset: string | null;
    roles: Record<string, { runner: string; model: string; source: string }>;
  };
  [key: string]: unknown;
};

test.describe("Fábrica space", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`renders presets with rollback, metrics table with filters, theme toggle & logout in ${theme}`, async ({
      page,
    }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      let failPatch = false;
      let activePreset: string | null = null;

      const controller = await mockApi(page, {
        "GET /api/meta": () => ({
          status: 200,
          body: {
            ...META_FIXTURE,
            effective_settings: {
              ...META_FIXTURE.effective_settings,
              active_preset: activePreset,
            },
          },
        }),
        "PATCH /api/settings/models": (req) => {
          if (failPatch) {
            return {
              status: 500,
              delayMs: 120,
              body: { detail: "No se pudo guardar la configuración" },
            };
          }
          const body = req.bodyJson as { active_preset?: string | null; clear_preset?: boolean };
          if (body.clear_preset) {
            activePreset = null;
          } else if (body.active_preset !== undefined) {
            activePreset = body.active_preset;
          }
          return {
            status: 200,
            body: {
              active_preset: activePreset,
              roles: {
                auditor: { runner: "opencode", model: "fast", source: "base" },
                builder: {
                  runner: activePreset === "balanced" ? "opencode" : "agy",
                  model: activePreset === "balanced" ? "sonnet" : "fast",
                  source: activePreset === "balanced" ? "preset" : "base",
                },
                discovery: { runner: "agy", model: "fast", source: "base" },
                spec_writer: { runner: "agy", model: "fast", source: "base" },
              },
            },
          };
        },
        "GET /api/metrics": (req) => {
          const params = new URLSearchParams(req.search);
          const wf = params.get("workflow");
          if (wf === "odd") {
            return { status: 200, body: { metrics: [] } };
          }
          return {
            status: 200,
            body: {
              metrics: [
                {
                  workflow_name: "sdd",
                  total_tasks: 6,
                  completed_tasks: 1,
                  failed_tasks: 1,
                  cancelled_tasks: 0,
                  active_tasks: 4,
                  success_rate: 0.5,
                  total_cost_usd: 0.097,
                  avg_cost_usd: 0.016166666666666666,
                  total_input_tokens: 2820,
                  total_output_tokens: 1450,
                  total_cached_tokens: 530,
                  avg_duration_sec: 7.083333333333333,
                  avg_step_runs: 0.8333333333333334,
                },
              ],
            },
          };
        },
      });

      const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
      await page.goto("/factory");

      await expect(page.getByRole("heading", { level: 1, name: "Fábrica" })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: "Modelos y presets" })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: "Métricas por workflow" })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: "Apariencia y sesión" })).toBeVisible();

      // Metrics table displays numeric values with .num
      const metricsTable = page.locator("table");
      await expect(metricsTable.getByRole("cell", { name: "sdd" })).toBeVisible();
      await expect(metricsTable.getByRole("cell", { name: "50%" })).toBeVisible();
      await expect(metricsTable.getByRole("cell", { name: "$0.016" })).toBeVisible();
      await expect(metricsTable.getByRole("cell", { name: "4.3k tok" })).toBeVisible();

      await expectHealthyView(page, `factory-populated-${theme}`, guard);

      // Change preset -> PATCH /api/settings/models
      const presetSelect = page.getByLabel("Preset activo");
      await presetSelect.selectOption("balanced");
      await expect.poll(() =>
        controller.requests.find((r) => r.method === "PATCH" && r.pathname === "/api/settings/models")
          ?.bodyJson,
      ).toEqual({ active_preset: "balanced" });
      await expect(presetSelect).toHaveValue("balanced");

      // 500 rolls back preset to balanced and shows alert
      failPatch = true;
      await presetSelect.selectOption("fast");
      await expect(page.getByRole("alert")).toContainText("No se pudo guardar la configuración");
      await expect(presetSelect).toHaveValue("balanced");
      failPatch = false;

      // Filter metrics by workflow -> empty state
      await page.getByRole("combobox", { name: "Workflow" }).selectOption("odd");
      await expect(page.getByText("Sin métricas registradas")).toBeVisible();
      await page.getByRole("combobox", { name: "Workflow" }).selectOption("");
      await expect(metricsTable.getByRole("cell", { name: "sdd" })).toBeVisible();

      // Theme toggle works
      const sessionSection = page.locator("section", {
        has: page.getByRole("heading", { level: 2, name: "Apariencia y sesión" }),
      });
      await sessionSection.getByRole("radio", { name: "Tema oscuro" }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

      // Logout calls POST /api/auth/logout and redirects to /login
      await page.getByRole("button", { name: "Cerrar sesión" }).click();
      await expect(page).toHaveURL(/\/login$/);
      expect(
        controller.requests.some((r) => r.method === "POST" && r.pathname === "/api/auth/logout"),
      ).toBe(true);
    });
  }

  test("handles Loading, Empty and Error states cleanly", async ({ page }) => {
    let failMetrics = true;
    await mockApi(page, {
      "GET /api/metrics": () => {
        if (failMetrics) {
          return { status: 500, delayMs: 200, body: { detail: "Metrics unavailable" } };
        }
        return { status: 200, body: { metrics: [] } };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/factory");

    await expect(page.getByRole("status", { name: "Cargando métricas" })).toBeVisible();
    await expect(page.getByRole("alert")).toContainText("Metrics unavailable");

    failMetrics = false;
    await page.getByRole("button", { name: "Reintentar" }).click();

    await expect(page.getByText("Sin métricas registradas")).toBeVisible();
    await expectHealthyView(page, "factory-empty", guard);
  });
});

test("Fábrica saves Codex model and reasoning independently", async ({ page }) => {
  const meta = structuredClone(META_FIXTURE);
  const controller = await mockApi(page, {
    "GET /api/meta": () => ({ body: meta }),
    "PATCH /api/settings/models": (req) => {
      const body = req.bodyJson as {
        role_overrides: { builder: { runner: string; model: string } };
      };
      meta.effective_settings.roles.builder = {
        ...body.role_overrides.builder,
        source: "override",
      };
      return { body: meta.effective_settings };
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto("/factory");
  await page.getByLabel("Runner para builder").selectOption("codex");
  await page.getByLabel("Modelo para builder").selectOption("gpt-6-luna");
  await page.getByLabel("Razonamiento para builder").selectOption("medium");
  await expect.poll(() =>
    controller.requests.filter((r) => r.method === "PATCH").at(-1)?.bodyJson,
  ).toEqual({ role_overrides: { builder: { runner: "codex", model: "gpt-6-luna@medium" } } });
  await expectHealthyView(page, "factory-codex", guard);
});
