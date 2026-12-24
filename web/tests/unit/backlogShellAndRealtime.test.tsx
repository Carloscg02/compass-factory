import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { queryKeys } from "@/api/keys";
import { createAppQueryClient } from "@/api/queryClient";
import type { MetaResponse } from "@/api/types";
import { LaunchConfigFields } from "@/features/discovery/LaunchConfigFields";
import { KNOWN_SSE_EVENTS } from "@/realtime/events";
import { RealtimeProvider } from "@/realtime/RealtimeProvider";
import { AppShell } from "@/shell/AppShell";
import { SPACES } from "@/shell/spaces";
import metaFixture from "../fixtures/api/meta.json";
import { server } from "./msw/server";

const META = metaFixture as unknown as MetaResponse;

class MockEventSource {
  static instances: MockEventSource[] = [];
  readyState = 1;
  url: string;
  private listeners = new Map<string, Set<(event: MessageEvent<string> | Event) => void>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: (event: MessageEvent<string> | Event) => void) {
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set();
      this.listeners.set(type, set);
    }
    set.add(listener);
  }

  removeEventListener(type: string, listener: (event: MessageEvent<string> | Event) => void) {
    this.listeners.get(type)?.delete(listener);
  }

  close() {
    this.readyState = 2;
  }

  emit(type: string, data: unknown) {
    const evt = new MessageEvent<string>(type, { data: JSON.stringify(data) });
    for (const fn of this.listeners.get(type) ?? []) {
      fn(evt);
    }
  }
}

describe("Task 5: Shell spaces, SSE backlog_updated & LaunchConfigFields", () => {
  const originalEventSource = globalThis.EventSource;

  beforeEach(() => {
    MockEventSource.instances = [];
    globalThis.EventSource = MockEventSource as unknown as typeof EventSource;
  });

  afterEach(() => {
    globalThis.EventSource = originalEventSource;
  });

  it("registers Backlog as the 4th space in SPACES and renders it in AppShell navigation", () => {
    server.use(http.get("/api/tasks", () => HttpResponse.json({ tasks: [] })));
    expect(SPACES.map((s) => s.label)).toEqual(["Atención", "Backlog", "Chat", "Discovery", "Fábrica"]);
    expect(SPACES.find((s) => s.id === "backlog")?.path).toBe("/backlog");

    const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
    const router = createMemoryRouter(
      [
        {
          path: "/",
          element: <AppShell />,
          children: [
            { index: true, element: <h1>Atención</h1> },
            { path: "backlog", element: <h1>Backlog</h1> },
          ],
        },
      ],
      { initialEntries: ["/backlog"] },
    );

    render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    const backlogLinks = screen.getAllByRole("link", { name: "Backlog" });
    expect(backlogLinks.length).toBeGreaterThan(0);
    expect(backlogLinks[0]).toHaveAttribute("aria-current", "page");
  });

  it("includes backlog_updated in KNOWN_SSE_EVENTS and invalidates backlog queries on event", () => {
    expect(KNOWN_SSE_EVENTS).toContain("backlog_updated");

    const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider>
          <div>child</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    expect(MockEventSource.instances).toHaveLength(1);
    act(() => {
      MockEventSource.instances[0].emit("backlog_updated", {
        event_type: "backlog_updated",
        task_id: "bl-1234",
      });
    });

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.backlogRoot });
  });

  it("renders shared LaunchConfigFields with workflow, preset, role overrides and pause toggle", () => {
    render(
      <LaunchConfigFields
        meta={META}
        workflowName="sdd"
        onWorkflowChange={vi.fn()}
        modelPreset=""
        onModelPresetChange={vi.fn()}
        roleOverrides={{}}
        onRoleOverridesChange={vi.fn()}
        pauseAfterSpec={false}
        onPauseAfterSpecChange={vi.fn()}
      />,
    );

    expect(screen.getByLabelText("Workflow")).toBeInTheDocument();
    expect(screen.getByLabelText("Preset de modelo")).toBeInTheDocument();
    expect(screen.getByLabelText("Runner (builder)")).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: /Pausar tras la spec/i })).toBeInTheDocument();
  });
});
