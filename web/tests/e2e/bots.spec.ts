import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const BOT = {
  bot_id: "0123456789ab",
  name: "Muse",
  created_at: "2026-12-27T10:00:00Z",
  last_used_at: "2026-12-27T11:00:00Z",
  grants: [{ repo_alias: "alpha", level: "launch", daily_proposals: 5, daily_launches: 2 }],
  recent_calls: [
    { at: "2026-12-27T11:00:00Z", tool: "propose_item", repo_alias: "alpha", outcome: "ok" },
  ],
};
const PROPOSAL = {
  proposal_id: "abcdef012345",
  bot_name: "Muse",
  repo_alias: "alpha",
  title: "Avisar cuando una tarea lleve más de una hora parada",
  reason: "Ayer una tarea esperó tu respuesta toda la tarde.",
  details: `Enlace largo: https://example.com/${"a".repeat(120)}`,
  created_at: "2026-12-27T10:00:00Z",
};

test("connects a bot, shows its key and edits it", async ({ page }) => {
  let bots: unknown[] = [];
  await mockApi(page, {
    "GET /api/bots": () => ({ status: 200, body: { bots, mcp_path: "/mcp" } }),
    "POST /api/bots": () => {
      bots = [BOT];
      return {
        status: 201,
        body: { bot: BOT, key: `kband_${"k".repeat(43)}`, mcp_path: "/mcp" },
      };
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto("/factory");
  await expect(page.getByText("Ningún bot conectado")).toBeVisible();
  await expectHealthyView(page, "bots-empty", guard);

  await page.getByRole("button", { name: "Conectar un bot" }).click();
  await page.getByLabel("Nombre").fill("Muse");
  await page.getByLabel("alpha", { exact: true }).selectOption("launch");
  await expect(page.getByLabel("Lanzamientos al día en alpha")).toBeVisible();
  await expectHealthyView(page, "bots-new", guard);
  await page.getByRole("button", { name: "Crear clave" }).click();
  await expect(page.getByText(/^kband_k+$/)).toBeVisible();
  await expectHealthyView(page, "bots-key", guard);
  await page.getByRole("button", { name: "Ya la he guardado" }).click();

  await page.getByRole("button", { name: /Muse/ }).click();
  await expect(page.getByText(/propose_item/)).toBeVisible();
  await expectHealthyView(page, "bots-edit", guard);
});

test("reads a whole proposal and accepts it", async ({ page }) => {
  let proposals = [PROPOSAL];
  await mockApi(page, {
    "GET /api/bot-proposals": () => ({ status: 200, body: { proposals } }),
    "POST /api/bot-proposals/abcdef012345/accept": () => {
      proposals = [];
      return { status: 200, body: { item: {} } };
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto("/backlog");
  await expect(page.getByRole("heading", { name: "Propuestas de tus bots" })).toBeVisible();
  await expectHealthyView(page, "proposals", guard);
  await page.getByRole("button", { name: /Avisar cuando/ }).click();
  await expect(page.getByText(PROPOSAL.details)).toBeVisible();
  await expectHealthyView(page, "proposal-open", guard);
  await page.getByRole("button", { name: "Añadir al backlog" }).click();
  await expect(page.getByRole("heading", { name: "Propuestas de tus bots" })).toBeHidden();
});
