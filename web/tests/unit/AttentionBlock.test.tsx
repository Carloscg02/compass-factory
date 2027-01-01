import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, MemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { queryKeys } from "@/api/keys";
import { createAppQueryClient } from "@/api/queryClient";
import type { TaskDetailResponse, TaskRecord } from "@/api/types";
import { AttentionBlock } from "@/features/attention/AttentionBlock";
import taskApprovalFixture from "../fixtures/api/task-approval.json";
import { server } from "./msw/server";

const BASE_TASK = taskApprovalFixture.task as unknown as TaskRecord;
const BASE_DETAIL = taskApprovalFixture as unknown as TaskDetailResponse;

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

  return { task, queryClient, invalidateSpy, ...view };
}

describe("AttentionBlock", () => {
  it("renders single primary 'Aprobar y mergear' and secondary 'Solo aprobar' on risk_gate", async () => {
    const user = userEvent.setup();
    const capturedBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
        }),
      ),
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
    expect(capturedBodies[0]).toEqual({
      note: "Merge now",
      merge: true,
      expected_pr_url: "https://github.com/org/repo/pull/42",
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.backlogRoot });

    await user.click(soloBtn);
    await waitFor(() => expect(capturedBodies).toHaveLength(2));
    expect(capturedBodies[1]).toEqual({ note: "Merge now", merge: false });
  });

  it("renders single 'Aprobar' button on intermediate pause_after_spec even if pr_url is set", async () => {
    const user = userEvent.setup();
    const capturedBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
        }),
      ),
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

  it("renders risk_gate briefing and clickable valid captures before action buttons", async () => {
    const user = userEvent.setup();
    const digest = "a1".repeat(32);
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
          verification_evidence: {
            stage_id: "verify",
            attempt: 1,
            candidate_digest: "cd".repeat(32),
            checks: [
              {
                command: "pytest -q",
                passed: true,
                exit_code: 0,
                duration_sec: 1.2,
                error_excerpt: null,
              },
            ],
            all_checks_passed: true,
            tampering: {
              flagged: true,
              deleted_test_files: [],
              modified_test_files: ["tests/test_api.py"],
              added_skip_markers: [],
              modified_check_configs: [],
              reasons: ["destructive edit in pre-existing test file: tests/test_api.py (-2 lines)"],
            },
            risk_level: "high_risk",
            triggered_risk_rules: [
              "max_diff_lines:460>400",
              "test_tampering:destructive edit in pre-existing test file: tests/test_api.py (-2 lines)",
            ],
            exception_summary: null,
            artifacts: [
              {
                path: "aprobacion-movil.png",
                kind: "screenshot",
                mime_type: "image/png",
                size_bytes: 2048,
                sha256: digest,
              },
            ],
            recorded_at: "2026-12-16T10:00:00+00:00",
            evidence_stale: false,
          },
          approval_summary: {
            change_summary: "Añade briefing ejecutivo y capturas clicables antes de aprobar.",
            change_summary_missing: false,
            risk_level: "high_risk",
            risk_label: "Riesgo alto · requiere revisión humana",
            risk_rules: [
              {
                code: "max_diff_lines:460>400",
                label: "Tamaño del diff",
                explanation: "El cambio modifica 460 líneas, por encima del límite de 400.",
              },
            ],
            checks: {
              total: 1,
              passed_count: 1,
              failed_count: 0,
              passed_commands: ["pytest -q"],
              failed_commands: [],
              summary: "1/1 comprobación superada",
            },
            tampering_flagged: true,
            tampering_audit: {
              status: "approved",
              label: "Candidato aprobado por el Auditor",
              detail:
                "El último paso del Auditor aprobó este candidato; el aviso permanece visible para tu revisión.",
              stage_id: "code_audit",
              attempt: 1,
              recorded_at: "2026-12-16T10:01:00+00:00",
            },
          },
        }),
      ),
    );

    renderAttention({
      current_stage: "risk_gate",
      pr_url: "https://github.com/org/repo/pull/42",
    });

    const summaryText = await screen.findByText(
      "Añade briefing ejecutivo y capturas clicables antes de aprobar.",
    );
    expect(summaryText).toBeVisible();
    expect(screen.getByText("Riesgo alto · requiere revisión humana")).toBeVisible();
    expect(screen.getByText(/El cambio modifica 460 líneas/)).toBeVisible();
    expect(screen.getByText("1/1 comprobación superada")).toBeVisible();
    expect(screen.getByText("Candidato aprobado por el Auditor")).toBeVisible();

    const thumbBtn = screen.getByRole("button", { name: "Ampliar aprobacion-movil.png" });
    const mergeBtn = screen.getByRole("button", { name: "Aprobar y mergear" });
    expect(
      thumbBtn.compareDocumentPosition(mergeBtn) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    await user.click(thumbBtn);
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByAltText("aprobacion-movil.png")).toHaveAttribute(
      "src",
      `/api/tasks/${BASE_TASK.task_id}/artifacts/aprobacion-movil.png?v=${digest}`,
    );
  });

  it("omits captures and hides auditor approval when evidence is stale or unvalidated", async () => {
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: true,
          verification_evidence: {
            stage_id: "verify",
            attempt: 1,
            candidate_digest: "cd".repeat(32),
            checks: [],
            all_checks_passed: true,
            tampering: {
              flagged: true,
              deleted_test_files: [],
              modified_test_files: ["tests/test_api.py"],
              added_skip_markers: [],
              modified_check_configs: [],
              reasons: ["destructive edit in pre-existing test file: tests/test_api.py (-1 lines)"],
            },
            risk_level: "high_risk",
            triggered_risk_rules: [],
            exception_summary: null,
            artifacts: [
              {
                path: "stale-shot.png",
                kind: "screenshot",
                mime_type: "image/png",
                size_bytes: 1024,
              },
            ],
            recorded_at: "2026-12-16T09:00:00+00:00",
            evidence_stale: true,
          },
          approval_summary: {
            change_summary: "Cambio previo.",
            change_summary_missing: false,
            risk_level: "high_risk",
            risk_label: "Riesgo alto · requiere revisión humana",
            risk_rules: [],
            checks: {
              total: 0,
              passed_count: 0,
              failed_count: 0,
              passed_commands: [],
              failed_commands: [],
              summary: "Sin comprobaciones registradas",
            },
            tampering_flagged: true,
            tampering_audit: {
              status: "approved",
              label: "Candidato aprobado por el Auditor",
              detail: "Aprobado antes.",
              stage_id: "code_audit",
              attempt: 1,
              recorded_at: "2026-12-16T09:01:00+00:00",
            },
          },
        }),
      ),
    );

    renderAttention({ current_stage: "risk_gate" });

    expect(await screen.findByText(/Evidencia desactualizada: se ocultan las capturas/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Ampliar stale-shot.png" })).toBeNull();
    expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();
  });

  it("omits captures and hides auditor approval when evidence_stale is missing", async () => {
    const detailWithoutStale: Record<string, unknown> = {
      ...BASE_DETAIL,
      verification_evidence: {
        stage_id: "verify",
        checks: [],
        all_checks_passed: true,
        tampering: {
          flagged: true,
          deleted_test_files: [],
          modified_test_files: ["tests/test_api.py"],
          added_skip_markers: [],
          modified_check_configs: [],
          reasons: ["destructive edit in pre-existing test file: tests/test_api.py (-1 lines)"],
        },
        risk_level: "high_risk",
        triggered_risk_rules: [],
        exception_summary: null,
        artifacts: [
          {
            path: "unknown-validity-shot.png",
            kind: "screenshot",
            mime_type: "image/png",
            size_bytes: 1024,
          },
        ],
        recorded_at: "2026-12-16T09:00:00+00:00",
      },
      approval_summary: {
        change_summary: "Cambio con vigencia desconocida.",
        change_summary_missing: false,
        risk_level: "high_risk",
        risk_label: "Riesgo alto · requiere revisión humana",
        risk_rules: [],
        checks: {
          total: 0,
          passed_count: 0,
          failed_count: 0,
          passed_commands: [],
          failed_commands: [],
          summary: "Sin comprobaciones registradas",
        },
        tampering_flagged: true,
        tampering_audit: {
          status: "approved",
          label: "Candidato aprobado por el Auditor",
          detail: "Aprobado antes.",
          stage_id: "code_audit",
          attempt: 1,
          recorded_at: "2026-12-16T09:01:00+00:00",
        },
      },
    };
    delete detailWithoutStale.evidence_stale;

    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () => HttpResponse.json(detailWithoutStale)),
    );

    renderAttention({ current_stage: "risk_gate" });

    expect(
      await screen.findByText(/Vigencia de evidencia no confirmada: capturas omitidas/),
    ).toBeVisible();
    expect(
      screen.getByText(/Vigencia de evidencia no confirmada: el dictamen del Auditor/),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "Ampliar unknown-validity-shot.png" })).toBeNull();
    expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();
  });

  it("shows error with Reintentar when risk_gate detail fails and recovers on retry", async () => {
    const user = userEvent.setup();
    let calls = 0;
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () => {
        calls += 1;
        if (calls === 1) {
          return HttpResponse.json({ detail: "Fallo temporal" }, { status: 500 });
        }
        return HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
          approval_summary: {
            change_summary: "Resumen recuperado tras reintento.",
            change_summary_missing: false,
            risk_level: "low_risk",
            risk_label: "Riesgo bajo",
            risk_rules: [],
            checks: {
              total: 1,
              passed_count: 1,
              failed_count: 0,
              passed_commands: ["pytest -q"],
              failed_commands: [],
              summary: "1/1 comprobación superada",
            },
            tampering_flagged: false,
            tampering_audit: null,
          },
        });
      }),
    );

    renderAttention({ current_stage: "risk_gate" });

    expect(await screen.findByText("No se pudo cargar el resumen de aprobación")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("Resumen recuperado tras reintento.")).toBeVisible();
  });

  it("distinguishes historical receipts without candidate_digest and never shows them as current", async () => {
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
          verification_evidence: {
            stage_id: "verify",
            checks: [
              {
                command: "pytest -q",
                passed: true,
                exit_code: 0,
                duration_sec: 1.0,
                error_excerpt: null,
              },
            ],
            all_checks_passed: true,
            tampering: {
              flagged: true,
              deleted_test_files: [],
              modified_test_files: ["tests/test_api.py"],
              added_skip_markers: [],
              modified_check_configs: [],
              reasons: ["destructive edit in pre-existing test file: tests/test_api.py (-1 lines)"],
            },
            risk_level: "high_risk",
            triggered_risk_rules: [],
            exception_summary: null,
            artifacts: [
              {
                path: "legacy-shot.png",
                kind: "screenshot",
                mime_type: "image/png",
                size_bytes: 1024,
              },
            ],
            recorded_at: "2026-12-16T09:00:00+00:00",
            evidence_stale: false,
          },
          approval_summary: {
            change_summary: "Cambio histórico sin huella.",
            change_summary_missing: false,
            risk_level: "high_risk",
            risk_label: "Riesgo alto · requiere revisión humana",
            risk_rules: [],
            checks: {
              total: 1,
              passed_count: 1,
              failed_count: 0,
              passed_commands: ["pytest -q"],
              failed_commands: [],
              summary: "1/1 comprobación superada",
            },
            tampering_flagged: true,
            tampering_audit: {
              status: "approved",
              label: "Candidato aprobado por el Auditor",
              detail: "Aprobado en recibo histórico.",
              stage_id: "code_audit",
              attempt: 1,
              recorded_at: "2026-12-16T09:01:00+00:00",
            },
          },
        }),
      ),
    );

    renderAttention({ current_stage: "risk_gate" });

    expect(
      await screen.findByText(/Evidencia histórica sin huella: las capturas no se muestran como vigentes/),
    ).toBeVisible();
    expect(
      screen.getByText(/Evidencia histórica sin huella: el dictamen del Auditor/),
    ).toBeVisible();
    expect(screen.getByText("1/1 comprobación superada (histórico sin huella)")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Ampliar legacy-shot.png" })).toBeNull();
    expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();
  });

  it("closes the image viewer when a live update replaces the valid receipt with a new version", async () => {
    const user = userEvent.setup();
    const digestV1 = "a1".repeat(32);
    const digestV2 = "b2".repeat(32);
    const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
    queryClient.setDefaultOptions({
      queries: { retry: false },
      mutations: { retry: false },
    });
    const task: TaskRecord = { ...BASE_TASK, current_stage: "risk_gate" };

    const makeDetail = (sha256: string, attempt: number): TaskDetailResponse => ({
      ...BASE_DETAIL,
      task,
      evidence_stale: false,
      verification_evidence: {
        stage_id: "verify",
        attempt,
        candidate_digest: "cd".repeat(32),
        checks: [
          {
            command: "pytest -q",
            passed: true,
            exit_code: 0,
            duration_sec: 1.0,
            error_excerpt: null,
          },
        ],
        all_checks_passed: true,
        tampering: {
          flagged: false,
          deleted_test_files: [],
          modified_test_files: [],
          added_skip_markers: [],
          modified_check_configs: [],
          reasons: [],
        },
        risk_level: "high_risk",
        triggered_risk_rules: [],
        exception_summary: null,
        artifacts: [
          {
            path: "aprobacion-movil.png",
            kind: "screenshot",
            mime_type: "image/png",
            size_bytes: 2048,
            sha256,
          },
        ],
        recorded_at: "2026-12-16T10:00:00+00:00",
        evidence_stale: false,
      },
      approval_summary: {
        change_summary: "Cambio con captura versionada.",
        change_summary_missing: false,
        risk_level: "high_risk",
        risk_label: "Riesgo alto · requiere revisión humana",
        risk_rules: [],
        checks: {
          total: 1,
          passed_count: 1,
          failed_count: 0,
          passed_commands: ["pytest -q"],
          failed_commands: [],
          summary: "1/1 comprobación superada",
        },
        tampering_flagged: false,
        tampering_audit: null,
      },
    });

    const wrap = (detail: TaskDetailResponse) => (
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/"]}>
          <AttentionBlock task={task} detail={detail} repoLabel="compass-factory" />
        </MemoryRouter>
      </QueryClientProvider>
    );

    const { rerender } = render(wrap(makeDetail(digestV1, 1)));
    const thumbV1 = screen.getByRole("button", { name: "Ampliar aprobacion-movil.png" });
    await user.click(thumbV1);
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByAltText("aprobacion-movil.png")).toHaveAttribute(
      "src",
      `/api/tasks/${task.task_id}/artifacts/aprobacion-movil.png?v=${digestV1}`,
    );

    rerender(wrap(makeDetail(digestV2, 2)));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByAltText("aprobacion-movil.png")).toHaveAttribute(
      "src",
      `/api/tasks/${task.task_id}/artifacts/aprobacion-movil.png?v=${digestV2}`,
    );
  });

  it("hides cached captures and approval when a subsequent detail refresh fails, and recovers on retry", async () => {
    const user = userEvent.setup();
    const digest = "c3".repeat(32);
    let phase: "initial" | "fail" | "recovered" = "initial";

    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () => {
        if (phase === "fail") {
          return HttpResponse.json({ detail: "Fallo al actualizar candidato" }, { status: 500 });
        }
        if (phase === "recovered") {
          return HttpResponse.json({
            ...BASE_DETAIL,
            evidence_stale: false,
            verification_evidence: {
              stage_id: "verify",
              attempt: 2,
              candidate_digest: "d4".repeat(32),
              checks: [
                {
                  command: "pytest -q",
                  passed: true,
                  exit_code: 0,
                  duration_sec: 1.0,
                  error_excerpt: null,
                },
              ],
              all_checks_passed: true,
              tampering: {
                flagged: false,
                deleted_test_files: [],
                modified_test_files: [],
                added_skip_markers: [],
                modified_check_configs: [],
                reasons: [],
              },
              risk_level: "low_risk",
              triggered_risk_rules: [],
              exception_summary: null,
              artifacts: [],
              recorded_at: "2026-12-16T10:10:00+00:00",
              evidence_stale: false,
            },
            approval_summary: {
              change_summary: "Nuevo candidato verificado tras reintento.",
              change_summary_missing: false,
              risk_level: "low_risk",
              risk_label: "Riesgo bajo",
              risk_rules: [],
              checks: {
                total: 1,
                passed_count: 1,
                failed_count: 0,
                passed_commands: ["pytest -q"],
                failed_commands: [],
                summary: "1/1 comprobación superada",
              },
              tampering_flagged: false,
              tampering_audit: null,
            },
          });
        }
        return HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
          verification_evidence: {
            stage_id: "verify",
            attempt: 1,
            candidate_digest: "cd".repeat(32),
            checks: [
              {
                command: "pytest -q",
                passed: true,
                exit_code: 0,
                duration_sec: 1.0,
                error_excerpt: null,
              },
            ],
            all_checks_passed: true,
            tampering: {
              flagged: true,
              deleted_test_files: [],
              modified_test_files: ["tests/test_api.py"],
              added_skip_markers: [],
              modified_check_configs: [],
              reasons: ["destructive edit in pre-existing test file: tests/test_api.py (-1 lines)"],
            },
            risk_level: "high_risk",
            triggered_risk_rules: [],
            exception_summary: null,
            artifacts: [
              {
                path: "aprobacion-movil.png",
                kind: "screenshot",
                mime_type: "image/png",
                size_bytes: 2048,
                sha256: digest,
              },
            ],
            recorded_at: "2026-12-16T10:00:00+00:00",
            evidence_stale: false,
          },
          approval_summary: {
            change_summary: "Candidato inicial aprobado.",
            change_summary_missing: false,
            risk_level: "high_risk",
            risk_label: "Riesgo alto · requiere revisión humana",
            risk_rules: [],
            checks: {
              total: 1,
              passed_count: 1,
              failed_count: 0,
              passed_commands: ["pytest -q"],
              failed_commands: [],
              summary: "1/1 comprobación superada",
            },
            tampering_flagged: true,
            tampering_audit: {
              status: "approved",
              label: "Candidato aprobado por el Auditor",
              detail: "El Auditor aprobó el candidato inicial.",
              stage_id: "code_audit",
              attempt: 1,
              recorded_at: "2026-12-16T10:01:00+00:00",
            },
          },
        });
      }),
    );

    const { queryClient } = renderAttention({ current_stage: "risk_gate" });

    expect(await screen.findByText("Candidato aprobado por el Auditor")).toBeVisible();
    expect(screen.getByRole("button", { name: "Ampliar aprobacion-movil.png" })).toBeVisible();

    phase = "fail";
    await queryClient.invalidateQueries({ queryKey: queryKeys.task(BASE_TASK.task_id) });

    expect(await screen.findByText("No se pudo cargar el resumen de aprobación")).toBeVisible();
    expect(screen.queryByText("Candidato aprobado por el Auditor")).toBeNull();
    expect(screen.queryByRole("button", { name: "Ampliar aprobacion-movil.png" })).toBeNull();

    phase = "recovered";
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText("Nuevo candidato verificado tras reintento.")).toBeVisible();
  });

  it("shows merge governance notice, sends expected_revision/expected_pr_url, keeps Solo aprobar non-merging, and recovers from 409", async () => {
    const user = userEvent.setup();
    const headSha = "deadbeefcafebabe1234567890abcdef12345678";
    const prUrl = "https://github.com/org/compass-factory/pull/32";
    const capturedBodies: Array<Record<string, unknown>> = [];
    let forceConflict = true;

    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
          task: { ...BASE_TASK, current_stage: "risk_gate", pr_url: prUrl },
          merge_governance: {
            classification: "protected_repo",
            requires_human_merge_approval: true,
            target_repo_identity: "github.com/org/compass-factory",
            candidate_head_sha: headSha,
            candidate_digest: "ab".repeat(32),
            pr_url: prUrl,
            triggered_reasons: ["governance:protected_repo:github.com/org/compass-factory"],
            identity_verified: true,
            approved_by: null,
            decision: "blocked",
            recorded_at: "2026-12-22T12:00:00+00:00",
          },
        }),
      ),
      http.post(`/api/tasks/${BASE_TASK.task_id}/approve`, async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        capturedBodies.push(body);
        if (forceConflict && body.merge === true) {
          forceConflict = false;
          return HttpResponse.json(
            { detail: "Merge authorization invalidated: revision changed." },
            { status: 409 },
          );
        }
        return HttpResponse.json({
          ...BASE_DETAIL,
          task: { ...BASE_TASK, status: "COMPLETED", pr_url: prUrl },
        });
      }),
    );

    renderAttention({ current_stage: "risk_gate", pr_url: prUrl });

    expect(await screen.findByText("Repositorio protegido (fábrica/arnés)")).toBeVisible();
    expect(screen.getByText("deadbeefcafe")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Aprobar y mergear" }));
    await waitFor(() => expect(capturedBodies).toHaveLength(1));
    expect(capturedBodies[0]).toEqual({
      merge: true,
      expected_revision: headSha,
      expected_pr_url: prUrl,
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("revision changed");
    expect(screen.getByRole("button", { name: "Recargar revisión" })).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Recargar revisión" }));
    await user.click(screen.getByRole("button", { name: "Solo aprobar" }));
    await waitFor(() => expect(capturedBodies).toHaveLength(2));
    // It does not merge, but it does say which revision was on screen.
    expect(capturedBodies[1]).toEqual({ merge: false, expected_revision: headSha });
  });

  it("groups test_tampering risk rules, shows the safe PR link and keeps one primary action", async () => {
    const prUrl = "https://github.com/org/repo/pull/42";
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
          task: { ...BASE_TASK, current_stage: "risk_gate", pr_url: prUrl },
          approval_summary: {
            change_summary: "Cambio con reglas de manipulación repetidas.",
            change_summary_missing: false,
            risk_level: "high_risk",
            risk_label: "Riesgo alto · requiere revisión humana",
            risk_rules: [
              {
                code: "max_diff_lines:460>400",
                label: "Tamaño del diff",
                explanation: "El cambio modifica 460 líneas.",
              },
              {
                code: "test_tampering:a",
                label: "Cambios en pruebas",
                explanation: "Edición destructiva en prueba A.",
              },
              {
                code: "test_tampering:b",
                label: "Cambios en pruebas",
                explanation: "Edición destructiva en prueba B.",
              },
            ],
            checks: {
              total: 1,
              passed_count: 1,
              failed_count: 0,
              passed_commands: ["pytest -q"],
              failed_commands: [],
              summary: "1/1 comprobación superada",
            },
            tampering_flagged: true,
            tampering_audit: {
              status: "approved",
              label: "Candidato aprobado por el Auditor",
              detail: "El Auditor aprobó el candidato.",
              stage_id: "review",
              attempt: 2,
              recorded_at: "2027-01-01T20:32:00Z",
            },
          },
        }),
      ),
    );

    const { container } = renderAttention({ current_stage: "risk_gate", pr_url: prUrl });

    expect(await screen.findByText("Cambio con reglas de manipulación repetidas.")).toBeVisible();
    expect(screen.getByText("El cambio modifica 460 líneas.")).toBeVisible();
    expect(screen.queryByText("Edición destructiva en prueba A.")).toBeNull();
    const toggle = screen.getByRole("button", { name: "Ver detalle (2)" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.setup().click(toggle);
    expect(screen.getByText("Edición destructiva en prueba A.")).toBeVisible();
    expect(screen.getByText("Edición destructiva en prueba B.")).toBeVisible();

    const prLink = screen.getByRole("link", { name: "PR #42" });
    expect(prLink).toHaveAttribute("href", prUrl);
    expect(prLink).toHaveAttribute("target", "_blank");
    expect(prLink).toHaveAttribute("rel", "noopener noreferrer");
    expect(container.querySelectorAll(".bg-accent-primary")).toHaveLength(1);
  });

  it("blocks Aprobar y mergear when repository identity is unverified", async () => {
    const prUrl = "https://github.com/org/unknown/pull/7";
    server.use(
      http.get(`/api/tasks/${BASE_TASK.task_id}`, () =>
        HttpResponse.json({
          ...BASE_DETAIL,
          evidence_stale: false,
          task: { ...BASE_TASK, current_stage: "risk_gate", pr_url: prUrl },
          merge_governance: {
            classification: "uncertain_identity",
            requires_human_merge_approval: true,
            target_repo_identity: "unknown",
            candidate_head_sha: null,
            candidate_digest: null,
            pr_url: prUrl,
            triggered_reasons: ["governance:uncertain_identity:pr_url_remote_mismatch"],
            identity_verified: false,
            approved_by: null,
            decision: "blocked",
            recorded_at: "2026-12-22T12:00:00+00:00",
          },
        }),
      ),
    );

    renderAttention({ current_stage: "risk_gate", pr_url: prUrl });
    expect(await screen.findByText("Identidad del repositorio no verificada")).toBeVisible();
    expect(screen.getByRole("button", { name: "Aprobar y mergear" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Solo aprobar" })).toBeEnabled();
  });
});
