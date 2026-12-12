import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type { MetaResponse, PatchModelSettingsBody } from "@/api/types";
import { PresetPanel } from "@/features/factory/PresetPanel";
import metaFixture from "../fixtures/api/meta.json";
import { server } from "./msw/server";

function cloneMeta(): MetaResponse {
  return structuredClone(metaFixture) as unknown as MetaResponse;
}

function renderPresetPanel() {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });

  render(
    <QueryClientProvider client={queryClient}>
      <PresetPanel />
    </QueryClientProvider>,
  );

  return { queryClient };
}

describe("PresetPanel", () => {
  it("separates saved Codex effort and sends the base model for automatic", async () => {
    const meta = cloneMeta();
    meta.effective_settings.roles.builder = {
      runner: "codex", model: "gpt-6-luna@xhigh", source: "override",
    };
    let patch: unknown;
    server.use(
      http.get("/api/meta", () => HttpResponse.json(meta)),
      http.patch("/api/settings/models", async ({ request }) => {
        patch = await request.json();
        return HttpResponse.json(meta.effective_settings);
      }),
    );
    const user = userEvent.setup();
    renderPresetPanel();
    expect(await screen.findByLabelText("Modelo para builder")).toHaveValue("gpt-6-luna");
    const effort = screen.getByLabelText("Razonamiento para builder");
    expect(effort).toHaveValue("xhigh");
    await user.selectOptions(effort, "");
    await waitFor(() => expect(patch).toEqual({
      role_overrides: { builder: { runner: "codex", model: "gpt-6-luna" } },
    }));
  });

  it("optimistically updates active_preset and sends PATCH /api/settings/models", async () => {
    const currentMeta = cloneMeta();
    let capturedPatch: PatchModelSettingsBody | null = null;
    let resolvePatch!: () => void;
    const patchGate = new Promise<void>((resolve) => {
      resolvePatch = resolve;
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(currentMeta)),
      http.patch("/api/settings/models", async ({ request }) => {
        capturedPatch = (await request.json()) as PatchModelSettingsBody;
        await patchGate;
        currentMeta.effective_settings = {
          ...currentMeta.effective_settings,
          active_preset: capturedPatch.active_preset ?? null,
        };
        return HttpResponse.json(currentMeta.effective_settings);
      }),
    );

    const user = userEvent.setup();
    renderPresetPanel();

    const presetSelect = (await screen.findByLabelText("Preset activo")) as HTMLSelectElement;
    expect(presetSelect.value).toBe("");

    await user.selectOptions(presetSelect, "balanced");

    // Optimistic update happens immediately before PATCH resolves
    expect(presetSelect.value).toBe("balanced");
    expect(capturedPatch).toEqual({ active_preset: "balanced" });

    resolvePatch();

    await waitFor(() => {
      expect(presetSelect.value).toBe("balanced");
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    // Clearing preset sends clear_preset: true
    await user.selectOptions(presetSelect, "");
    await waitFor(() => {
      expect(capturedPatch).toEqual({ clear_preset: true });
    });
    expect(presetSelect.value).toBe("");
  });

  it("rolls back optimistic preset and shows alert when PATCH /api/settings/models returns 500", async () => {
    const currentMeta = cloneMeta();
    let rejectPatch!: () => void;
    const patchGate = new Promise<void>((resolve) => {
      rejectPatch = resolve;
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(currentMeta)),
      http.patch("/api/settings/models", async () => {
        await patchGate;
        return HttpResponse.json({ detail: "Settings store unavailable." }, { status: 500 });
      }),
    );

    const user = userEvent.setup();
    renderPresetPanel();

    const presetSelect = (await screen.findByLabelText("Preset activo")) as HTMLSelectElement;
    expect(presetSelect.value).toBe("");

    await user.selectOptions(presetSelect, "fast");
    // Optimistically set while in-flight
    expect(presetSelect.value).toBe("fast");

    rejectPatch();

    // Rolled back on 500 + alert shown
    await waitFor(() => {
      expect(presetSelect.value).toBe("");
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("Settings store unavailable.");
  });

  it("sends role_overrides and reset_role_overrides payloads", async () => {
    const currentMeta = cloneMeta();
    const patches: PatchModelSettingsBody[] = [];

    server.use(
      http.get("/api/meta", () => HttpResponse.json(currentMeta)),
      http.patch("/api/settings/models", async ({ request }) => {
        const body = (await request.json()) as PatchModelSettingsBody;
        patches.push(body);
        if (body.reset_role_overrides) {
          currentMeta.effective_settings.roles.builder = {
            runner: "agy",
            model: "fast",
            source: "base",
          };
        } else if (body.role_overrides?.builder) {
          currentMeta.effective_settings.roles.builder = {
            ...body.role_overrides.builder,
            source: "override",
          };
        }
        return HttpResponse.json(currentMeta.effective_settings);
      }),
    );

    const user = userEvent.setup();
    renderPresetPanel();

    const builderRunner = await screen.findByLabelText("Runner para builder");
    await user.selectOptions(builderRunner, "opencode");

    await waitFor(() => {
      expect(patches[0]).toEqual({
        role_overrides: {
          builder: { runner: "opencode", model: "fast" },
        },
      });
    });

    const resetBtn = await screen.findByRole("button", { name: "Restablecer overrides" });
    await waitFor(() => expect(resetBtn).toBeEnabled());
    await user.click(resetBtn);

    await waitFor(() => {
      expect(patches[1]).toEqual({ reset_role_overrides: true });
    });
  });
});
