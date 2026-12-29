import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type { ContractPreview, ContractTerms, DiscoveryConfirmBody, MetaResponse } from "@/api/types";
import { NewTaskSheet } from "@/features/task/NewTaskSheet";
import { LaunchSheet } from "@/features/discovery/LaunchSheet";
import contractFixture from "../fixtures/api/contract-preview.json";
import metaFixture from "../fixtures/api/meta.json";
import sessionFixture from "../fixtures/api/discovery-session.json";
import { server } from "./msw/server";

const META = metaFixture as unknown as MetaResponse;

function renderLaunchSheet(onClose = vi.fn(), meta = META) {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });

  const router = createMemoryRouter(
    [
      {
        path: "/discovery/:sessionId",
        element: (
          <LaunchSheet
            open
            onClose={onClose}
            sessionId="disc-b38c6153"
            meta={meta}
          />
        ),
      },
      {
        path: "/tasks/:taskId/thread",
        element: <h1>Task Thread View</h1>,
      },
    ],
    { initialEntries: ["/discovery/disc-b38c6153"] },
  );

  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  return { router, onClose };
}

const CONTRACT: ContractPreview = contractFixture;
const { terms, digest, source_rev } = CONTRACT;

/** Server that checks edited terms like the real one: blank answers are gaps. */
function serveContract(first: Partial<ContractPreview> = {}, checked: Partial<ContractPreview> = {}) {
  const sent: ContractTerms[] = [];
  server.use(
    http.post("/api/contracts/preview", async ({ request }) => {
      const body = (await request.json()) as { terms?: ContractTerms };
      if (!body.terms) return HttpResponse.json({ ...CONTRACT, ...first });
      sent.push(body.terms);
      return HttpResponse.json({ ...CONTRACT, terms: body.terms, digest: "d2", ...checked });
    }),
  );
  return sent;
}

function captureLaunch() {
  const bodies: DiscoveryConfirmBody[] = [];
  server.use(
    http.post("/api/discovery/sessions/disc-b38c6153/confirm", async ({ request }) => {
      bodies.push((await request.json()) as DiscoveryConfirmBody);
      return HttpResponse.json({ session: sessionFixture.session, task: { task_id: "t-1" } });
    }),
  );
  return bodies;
}

const launchButton = () => screen.getByRole("button", { name: "Lanzar" });
const showOptions = async (user: ReturnType<typeof userEvent.setup>) =>
  user.click(screen.getByRole("button", { name: "Opciones de ejecución" }));

const OPEN: Partial<ContractPreview> = {
  terms: { ...terms, decisiones: [{ pregunta: "¿Qué moneda se usa?", respuesta: "" }] },
  gaps: ["Falta decidir: ¿Qué moneda se usa?"],
};

describe("LaunchSheet", () => {
  beforeEach(() => {
    serveContract();
  });

  it("shows the agreement in plain words and keeps paths and ids folded", async () => {
    const user = userEvent.setup();
    renderLaunchSheet();
    const view = await screen.findByRole("region", { name: "Contrato del encargo" });
    for (const text of [
      terms.resultado, terms.criterios[0].texto, "Hasta 40 llamadas a agentes",
      "PR contra la rama principal", /Puede cambiar 2 partes/, /prohibido tocar 1 parte/,
    ]) {
      expect(view).toHaveTextContent(text);
    }
    expect(view).not.toHaveTextContent(/CA-1|new-seam-test|src\/metrics/);
    await user.click(screen.getByRole("button", { name: "Ver y editar los detalles" }));
    expect(screen.getByLabelText("Rutas que se pueden cambiar")).toHaveValue(
      terms.alcance.permitir.join("\n"),
    );
    expect(screen.getByLabelText("Identificador del criterio 1")).toHaveValue("CA-1");
  });

  it("confirms after answering what was open, with the terms checked by the server", async () => {
    const sent = serveContract(OPEN);
    const bodies = captureLaunch();
    const user = userEvent.setup();
    const { router } = renderLaunchSheet();
    expect(await screen.findByText(/te la preguntará antes de construir/)).toBeInTheDocument();
    // Enter closes the answer. Launching needs the button.
    await user.type(screen.getByLabelText("¿Qué moneda se usa?"), "Euros{Enter}");
    expect(bodies).toEqual([]);
    await user.click(launchButton());
    await waitFor(() => expect(router.state.location.pathname).toBe("/tasks/t-1/thread"));
    expect(sent.at(-1)?.decisiones[0].respuesta).toBe("Euros");
    expect(bodies[0].contract).toEqual({ terms: sent.at(-1), digest: "d2", source_rev, confirm: true });
  });

  it("keeps the validation errors visible while correcting a draft", async () => {
    const errors = ["La ruta «../x» tiene que ser relativa al proyecto."];
    serveContract({ errors, gaps: errors });
    const user = userEvent.setup();
    renderLaunchSheet();
    expect(await screen.findByText(errors[0])).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Ver y editar los detalles" }));
    await user.type(screen.getByLabelText("Rutas prohibidas"), "src/");
    expect(screen.getByText(errors[0])).toBeVisible();
    expect(launchButton()).toBeEnabled();
  });

  it("launches nothing when the edited terms cannot be used", async () => {
    const errors = ["La ruta «../x» tiene que ser relativa al proyecto."];
    serveContract({}, { gaps: errors, errors });
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet();
    await screen.findByText("Listo para lanzar");
    await user.click(screen.getByRole("button", { name: "Ver y editar los detalles" }));
    await user.type(screen.getByLabelText("Rutas prohibidas"), "\n../x");
    await user.click(launchButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("../x");
    expect(bodies).toEqual([]);
  });

  it("does not launch an edit made over an order that changed meanwhile", async () => {
    serveContract({}, { source_rev: "r2" });
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet();
    await user.type(await screen.findByLabelText("¿Qué moneda se usa?"), "!");
    await user.click(launchButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("ha cambiado");
    expect(bodies).toEqual([]);
  });

  it("offers an explicit assisted launch for a plain idea without requiring a form", async () => {
    const empty = {
      ...terms, resultado: "", criterios: [], decisiones: [],
      alcance: { permitir: [], prohibir: [] },
    };
    serveContract({
      terms: empty, automatic_merge: true,
      gaps: ["Falta al menos un criterio esencial.", "Falta decir qué partes del proyecto se pueden cambiar."],
    });
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet();
    expect(await screen.findByText(/La fábrica completa lo que falta/)).toBeInTheDocument();
    expect(screen.getByText("Falta al menos un criterio esencial.")).toBeInTheDocument();
    expect(screen.getByText("Falta decir qué partes del proyecto se pueden cambiar.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /sin fusión/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lanzar" })).not.toBeInTheDocument();
    expect(bodies).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Lanzar en modo asistido" }));
    // Nobody agreed to a complete order, so it never merges alone.
    await waitFor(() => expect(bodies[0]?.contract).toMatchObject({ terms: empty, confirm: false }));
  });

  it("does not promise that an order just completed will wait for the person", async () => {
    serveContract({ ...OPEN, automatic_merge: true }, { automatic_merge: true });
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet();
    await user.type(await screen.findByLabelText("¿Qué moneda se usa?"), "Euros");
    expect(screen.queryByText(/La fábrica completa lo que falta/)).not.toBeInTheDocument();
    expect(screen.getByText(/Si queda algo por completar/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lanzar sin fusión automática" })).toBeEnabled();
    await user.click(launchButton());
    await waitFor(() => expect(bodies[0]?.contract?.confirm).toBe(true));
  });

  it("offers to launch a complete order without its automatic merge", async () => {
    serveContract({ automatic_merge: true });
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet();
    await user.click(await screen.findByRole("button", { name: "Lanzar sin fusión automática" }));
    await waitFor(() => expect(bodies[0]?.contract?.confirm).toBe(false));
  });

  it("checks a modified order before launching it without automatic merge", async () => {
    serveContract({ ...OPEN, automatic_merge: true }, { automatic_merge: true });
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet();
    await user.type(await screen.findByLabelText("¿Qué moneda se usa?"), "Euros");
    await user.click(screen.getByRole("button", { name: "Lanzar sin fusión automática" }));
    await waitFor(() => expect(bodies[0]?.contract).toMatchObject({
      confirm: false,
      digest: "d2",
      terms: { decisiones: [{ pregunta: "¿Qué moneda se usa?", respuesta: "Euros" }] },
    }));
  });

  it("asks for assisted launch when an edited order still has gaps after choosing no merge", async () => {
    serveContract({ ...OPEN, automatic_merge: true }, { gaps: OPEN.gaps, automatic_merge: true });
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet();
    await user.click(await screen.findByRole("button", { name: "Ver y editar los detalles" }));
    await user.type(screen.getByLabelText("Resultado esperado"), " y el tiempo de ejecución");
    await user.click(screen.getByRole("button", { name: "Lanzar sin fusión automática" }));
    const assisted = await screen.findByRole("button", { name: "Lanzar en modo asistido" });
    expect(bodies).toEqual([]);
    await user.click(assisted);
    await waitFor(() => expect(bodies[0]?.contract).toMatchObject({ confirm: false, digest: "d2" }));
  });

  it("offers a retry when the contract cannot be loaded", async () => {
    server.use(
      http.post("/api/contracts/preview", () => HttpResponse.json({ detail: "x" }, { status: 500 })),
    );
    renderLaunchSheet();
    expect(await screen.findByRole("button", { name: "Reintentar" })).toBeInTheDocument();
    expect(launchButton()).toBeDisabled();
  });

  it("keeps Codex reasoning across models and clears it on a runner switch", async () => {
    const user = userEvent.setup();
    renderLaunchSheet();
    await showOptions(user);
    const runner = screen.getByLabelText("Runner (builder)");
    const label = "Razonamiento (builder)";
    await user.selectOptions(runner, "codex");
    await user.selectOptions(screen.getByLabelText(label), "high");
    await user.selectOptions(screen.getByLabelText("Modelo (builder)"), "gpt-6-luna");
    expect(screen.getByLabelText(label)).toHaveValue("high");
    await user.selectOptions(runner, "opencode");
    expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    await user.selectOptions(runner, "codex");
    expect(screen.getByLabelText(label)).toHaveValue("");
  });

  it("submits workflow_name, model_preset, role_overrides and pause_after_spec and navigates to task thread", async () => {
    let capturedBody: DiscoveryConfirmBody | null = null;
    server.use(
      http.post("/api/discovery/sessions/disc-b38c6153/confirm", async ({ request }) => {
        capturedBody = (await request.json()) as DiscoveryConfirmBody;
        return HttpResponse.json({
          session: {
            ...sessionFixture.session,
            status: "CONFIRMED",
            created_task_id: "task-created-123",
          },
          task: {
            task_id: "task-created-123",
            repo_path: sessionFixture.session.repo_path,
            title: "Panel de metricas por repo",
            status: "QUEUED",
            current_stage: "spec",
            paused_from_stage: null,
            retry_after: null,
            worktree_path: null,
            branch_name: null,
            error: null,
            total_input_tokens: 0,
            total_output_tokens: 0,
            total_cached_tokens: 0,
            total_cost_usd: 0,
            created_at: "2026-12-11T09:00:00Z",
            updated_at: "2026-12-11T09:00:00Z",
            pr_url: null,
            context_brief: sessionFixture.session.latest_brief,
            pause_after_spec: Boolean(capturedBody?.pause_after_spec),
            pending_decision_json: null,
            depends_on_task_id: null,
            workflow_name: capturedBody?.workflow_name ?? "sdd",
            model_preset: capturedBody?.model_preset ?? null,
            role_overrides_json: null,
            verification_evidence_json: null,
            source_issue_number: null,
            source_issue_url: null,
            verification_evidence: null,
            pending_decision: null,
          },
        });
      }),
    );

    const onClose = vi.fn();
    const user = userEvent.setup();
    const { router } = renderLaunchSheet(onClose);

    await screen.findByText("Listo para lanzar");
    await showOptions(user);
    // SDD starts with only SDD roles and no refuter toggle
    expect(screen.getByLabelText("Runner (spec_writer)")).toBeInTheDocument();
    expect(screen.getByLabelText("Runner (builder)")).toBeInTheDocument();
    expect(screen.getByLabelText("Runner (auditor)")).toBeInTheDocument();
    expect(screen.queryByLabelText("Runner (worker)")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("switch", { name: /Refutación adversarial/i }),
    ).not.toBeInTheDocument();

    // Pick an SDD override before switching to verify pruning
    await user.selectOptions(screen.getByLabelText("Runner (builder)"), "opencode");

    await user.selectOptions(screen.getByLabelText("Workflow"), "odd");
    expect(screen.queryByLabelText("Runner (spec_writer)")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Runner (builder)")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Runner (auditor)")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Runner (explorer)")).toBeInTheDocument();
    expect(screen.getByLabelText("Runner (worker)")).toBeInTheDocument();
    expect(screen.getByLabelText("Runner (reviewer)")).toBeInTheDocument();
    expect(screen.getByLabelText("Runner (consolidator)")).toBeInTheDocument();
    expect(screen.queryByLabelText("Runner (refuter)")).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Preset de modelo"), "balanced");
    await user.selectOptions(screen.getByLabelText("Runner (worker)"), "opencode");
    await user.selectOptions(screen.getByLabelText("Modelo (worker)"), "sonnet");
    await user.click(screen.getByRole("switch", { name: /Pausar tras explore/i }));

    await user.click(screen.getByRole("button", { name: "Lanzar" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/tasks/task-created-123/thread");
    });

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(capturedBody).toEqual({
      workflow_name: "odd",
      model_preset: "balanced",
      role_overrides: {
        worker: { runner: "opencode", model: "sonnet" },
      },
      pause_after_spec: true,
      contract: { terms, digest, source_rev, confirm: true },
    });
  });

  it("reveals refuter overrides and sends enable_refuter when toggled on in odd, and prunes on toggle off", async () => {
    let capturedBody: DiscoveryConfirmBody | null = null;
    server.use(
      http.post("/api/discovery/sessions/disc-b38c6153/confirm", async ({ request }) => {
        capturedBody = (await request.json()) as DiscoveryConfirmBody;
        return HttpResponse.json({
          session: { ...sessionFixture.session, status: "CONFIRMED", created_task_id: "t-ref-1" },
          task: { task_id: "t-ref-1" },
        });
      }),
    );

    const user = userEvent.setup();
    renderLaunchSheet();
    await screen.findByText("Listo para lanzar");
    await showOptions(user);
    await user.selectOptions(screen.getByLabelText("Workflow"), "odd");

    const refuterSwitch = screen.getByRole("switch", { name: /Refutación adversarial/i });
    await user.click(refuterSwitch);
    expect(screen.getByLabelText("Runner (refuter)")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Runner (refuter)"), "codex");
    await user.selectOptions(screen.getByLabelText("Modelo (refuter)"), "gpt-6-luna");

    // Toggle off -> hides & prunes, then toggle back on -> clean default
    await user.click(refuterSwitch);
    expect(screen.queryByLabelText("Runner (refuter)")).not.toBeInTheDocument();
    await user.click(refuterSwitch);
    expect(screen.getByLabelText("Runner (refuter)")).toHaveValue("");

    await user.selectOptions(screen.getByLabelText("Runner (refuter)"), "opencode");
    await user.click(launchButton());

    await waitFor(() => expect(capturedBody).not.toBeNull());
    expect(capturedBody).toEqual({
      workflow_name: "odd",
      model_preset: null,
      role_overrides: {
        refuter: { runner: "opencode", model: "fast" },
      },
      pause_after_spec: false,
      enable_refuter: true,
      contract: { terms, digest, source_rev, confirm: true },
    });
  });

  it("lets a repository switch from the historical default to its own odd profile", async () => {
    const user = userEvent.setup();
    const odd = META.workflows.find((profile) => profile.name === "odd")!;
    renderLaunchSheet(vi.fn(), {
      ...META, default_workflow: "compass-odd",
      legacy_workflows: { "compass-odd": odd },
      workflows: [{ ...odd, stages: odd.stages?.filter((stage) => stage.id !== "review") }],
    });
    await showOptions(user);
    const select = screen.getByLabelText("Workflow");
    expect(select).toHaveDisplayValue(/odd.*por defecto/i);
    expect(screen.getByLabelText("Runner (reviewer)")).toBeInTheDocument();
    await user.selectOptions(select, "odd");
    expect(screen.queryByLabelText("Runner (reviewer)")).not.toBeInTheDocument();
  });

  it("identifies an unlisted no-review default and submits the actual workflow", async () => {
    const bodies = captureLaunch();
    const user = userEvent.setup();
    renderLaunchSheet(vi.fn(), { ...META, default_workflow: "odd-no-rdd" });
    await screen.findByText("Listo para lanzar");
    await showOptions(user);
    expect(screen.getByLabelText("Workflow")).toHaveDisplayValue(/odd.*sin revisión/i);
    expect(screen.queryByLabelText("Runner (reviewer)")).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: /Refutación adversarial/i })).not.toBeInTheDocument();
    await user.click(launchButton());
    await waitFor(() => expect(bodies[0]?.workflow_name).toBe("odd-no-rdd"));
  });

  it("submits default payload with null preset and role_overrides when unchanged", async () => {
    let capturedBody: DiscoveryConfirmBody | null = null;
    server.use(
      http.post("/api/discovery/sessions/disc-b38c6153/confirm", async ({ request }) => {
        capturedBody = (await request.json()) as DiscoveryConfirmBody;
        return HttpResponse.json({
          session: { ...sessionFixture.session, status: "CONFIRMED", created_task_id: "task-default-1" },
          task: {
            task_id: "task-default-1",
            repo_path: sessionFixture.session.repo_path,
            title: "Panel de metricas por repo",
            status: "QUEUED",
            current_stage: "spec",
            paused_from_stage: null,
            retry_after: null,
            worktree_path: null,
            branch_name: null,
            error: null,
            total_input_tokens: 0,
            total_output_tokens: 0,
            total_cached_tokens: 0,
            total_cost_usd: 0,
            created_at: "2026-12-11T09:00:00Z",
            updated_at: "2026-12-11T09:00:00Z",
            pr_url: null,
            context_brief: null,
            pause_after_spec: false,
            pending_decision_json: null,
            depends_on_task_id: null,
            workflow_name: "sdd",
            model_preset: null,
            role_overrides_json: null,
            verification_evidence_json: null,
            source_issue_number: null,
            source_issue_url: null,
            verification_evidence: null,
            pending_decision: null,
          },
        });
      }),
    );

    const user = userEvent.setup();
    const { router } = renderLaunchSheet();

    await screen.findByText("Listo para lanzar");
    await user.click(screen.getByRole("button", { name: "Lanzar" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/tasks/task-default-1/thread");
    });

    expect(capturedBody).toEqual({
      workflow_name: "sdd",
      model_preset: null,
      role_overrides: null,
      pause_after_spec: false,
      contract: { terms, digest, source_rev, confirm: true },
    });
  });

  it("displays an inline alert and stays open when confirm fails", async () => {
    server.use(
      http.post("/api/discovery/sessions/disc-b38c6153/confirm", () =>
        HttpResponse.json({ detail: "Discovery session has an operation in flight." }, { status: 409 }),
      ),
    );

    const onClose = vi.fn();
    const user = userEvent.setup();
    renderLaunchSheet(onClose);

    await screen.findByText("Listo para lanzar");
    await user.click(screen.getByRole("button", { name: "Lanzar" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Discovery session has an operation in flight.",
    );
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Ver la versión actual" })).toBeEnabled();
  });
});

it("uses the selected repository's workflow and drops stale refuter options on a new task", async () => {
  const requestBodies: unknown[] = [];
  const odd = META.workflows.find((profile) => profile.name === "odd")!;
  const beta = {
    default_workflow: "local",
    workflows: [{
      ...odd, name: "local",
      stages: [{ ...odd.stages![0], role: "navigator" }],
    }],
  };
  server.use(
    http.get("/api/meta", () => HttpResponse.json({ ...META, repo_workflows: { beta } })),
    http.post("/api/tasks", async ({ request }) => {
      requestBodies.push(await request.json());
      return HttpResponse.json({ task: { task_id: "new" } }, { status: 201 });
    }),
  );
  const router = createMemoryRouter([
    { path: "/", element: <NewTaskSheet open onClose={vi.fn()} /> },
    { path: "/tasks/new/thread", element: <h1>Task</h1> },
  ]);
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={createAppQueryClient({ onUnauthorized: vi.fn() })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  await screen.findByRole("option", { name: "odd" });
  await user.type(screen.getByLabelText(/Título/), "Check workflow");
  await user.selectOptions(screen.getByLabelText("Workflow"), "odd");
  await user.click(screen.getByRole("switch", { name: /Refutación adversarial/ }));
  await user.selectOptions(screen.getByLabelText("Runner (refuter)"), "codex");
  await user.selectOptions(screen.getByLabelText("Repositorio"), "beta");
  expect(screen.getByLabelText("Workflow")).toHaveValue("local");
  expect(screen.getByLabelText("Runner (navigator)")).toBeInTheDocument();
  expect(screen.queryByRole("switch", { name: /Refutación adversarial/ })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Crear tarea" }));
  await waitFor(() => expect(requestBodies[0]).toMatchObject({
    repo_alias: "beta", workflow_name: "local", role_overrides: null,
  }));
  expect(requestBodies[0]).not.toHaveProperty("enable_refuter", true);
});
