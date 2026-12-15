import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { queryKeys } from "@/api/keys";
import { createAppQueryClient } from "@/api/queryClient";
import type { TaskRecord } from "@/api/types";
import { AttentionBlock } from "@/features/attention/AttentionBlock";
import taskApprovalFixture from "../fixtures/api/task-approval.json";
import { server } from "./msw/server";

const BASE_TASK = taskApprovalFixture.task as unknown as TaskRecord;

function renderAttention(overrides: Partial<TaskRecord> = {}) {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });
  const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
  const task: TaskRecord = { ...BASE_TASK, ...overrides };

  const router = createMemoryRouter(
    [
      {
        path: "/",
        element: <AttentionBlock task={task} repoLabel="compass-factory" showHeaderLink />,
      },
      {
        path: "/tasks/:taskId/thread",
        element: <h1>Thread View</h1>,
      },
    ],
    { initialEntries: ["/"] },
  );

  const view = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  return { task, invalidateSpy, ...view };
}

describe("AttentionBlock", () => {
  it("renders single primary 'Aprobar y mergear' and secondary 'Solo aprobar' on risk_gate", async () => {
    const user = userEvent.setup();
    const capturedBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.post(`/api/tasks/${BASE_TASK.task_id}/approve`, async ({ request }) => {
        capturedBodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          ...taskApprovalFixture,
          task: { ...BASE_TASK, status: "COMPLETED" },
        });
      }),
    );

    const { invalidateSpy, container } = renderAttention({
      current_stage: "risk_gate",
      pr_url: "https://github.com/org/repo/pull/42",
    });

    const mergeBtn = screen.getByRole("button", { name: "Aprobar y mergear" });
    const soloBtn = screen.getByRole("button", { name: "Solo aprobar" });
    const changesLink = screen.getByRole("link", { name: "Pedir cambios" });

    expect(mergeBtn).toBeVisible();
    expect(soloBtn).toBeVisible();
    expect(changesLink).toBeVisible();
    expect(screen.queryByRole("button", { name: "Aprobar" })).not.toBeInTheDocument();

    // Design gate: single primary CTA per view
    expect(container.querySelectorAll(".bg-accent-primary")).toHaveLength(1);
    expect(mergeBtn).toHaveClass("bg-accent-primary");
    expect(soloBtn).not.toHaveClass("bg-accent-primary");

    await user.type(screen.getByLabelText("Nota (opcional)"), "Merge now");
    await user.click(mergeBtn);

    await waitFor(() => expect(capturedBodies).toHaveLength(1));
    expect(capturedBodies[0]).toEqual({ note: "Merge now", merge: true });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.backlogRoot });

    await user.click(soloBtn);
    await waitFor(() => expect(capturedBodies).toHaveLength(2));
    expect(capturedBodies[1]).toEqual({ note: "Merge now", merge: false });
  });

  it("renders single 'Aprobar' button on intermediate pause_after_spec even if pr_url is set", async () => {
    const user = userEvent.setup();
    const capturedBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.post(`/api/tasks/${BASE_TASK.task_id}/approve`, async ({ request }) => {
        capturedBodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          ...taskApprovalFixture,
          task: { ...BASE_TASK, status: "QUEUED", current_stage: "plan" },
        });
      }),
    );

    renderAttention({
      current_stage: "spec",
      pause_after_spec: true,
      pr_url: "https://github.com/org/repo/pull/42",
    });

    expect(screen.queryByRole("button", { name: "Aprobar y mergear" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Solo aprobar" })).not.toBeInTheDocument();
    const approveBtn = screen.getByRole("button", { name: "Aprobar" });
    await user.click(approveBtn);

    await waitFor(() => expect(capturedBodies).toHaveLength(1));
    expect(capturedBodies[0]).toEqual({});
  });

  it("treats PR awaiting approval outside spec/explore as final approval", () => {
    renderAttention({
      current_stage: "audit",
      pause_after_spec: false,
      pr_url: "https://github.com/org/repo/pull/42",
    });

    expect(screen.getByRole("button", { name: "Aprobar y mergear" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Solo aprobar" })).toBeVisible();
  });
});
