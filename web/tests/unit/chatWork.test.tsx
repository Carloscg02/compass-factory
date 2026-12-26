import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import type { ChatThread } from "@/features/chat/types";
import { parseUnifiedDiff } from "@/features/diff/parseUnifiedDiff";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const ID = "a".repeat(32);
const PR = "https://github.com/alguien/demo/pull/7";
const base: ChatThread = {
  id: ID, title: "Arregla el saludo", agent: "claude", repo: "demo", status: "idle", rev: 4, updated_at: 1, about: null,
};
const added = (path: string, line: string) =>
  `diff --git a/${path} b/${path}\nnew file mode 100644\n--- /dev/null\n+++ b/${path}\n@@ -0,0 +1 @@\n+${line}\n`;

let sent: { method: string; path: string; body: unknown }[];
let patch: string;

function open(path: string, thread = base, works = true) {
  const note = async (request: Request) => {
    const text = await request.text();
    sent.push({ method: request.method, path: new URL(request.url).pathname, body: text ? JSON.parse(text) : null });
  };
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () =>
      HttpResponse.json({ agents: [{ name: "claude", label: "Claude", works }, { name: "otro", label: "Otro" }], repos: ["demo"] })),
    http.get("/api/chat/accounts", () => HttpResponse.json([])),
    http.get("/api/chat/agents/:name/choices", () => HttpResponse.json([])),
    http.get("/api/chat/threads", () => HttpResponse.json([thread])),
    http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ thread, items: [], more: false, rev: 4 })),
    http.get(`/api/chat/threads/${ID}/changes`, () => HttpResponse.json({ patch, mark: patch && "b".repeat(64) })),
    http.post("/api/chat/threads", async ({ request }) => {
      await note(request);
      return HttpResponse.json(thread, { status: 201 });
    }),
    http.patch(`/api/chat/threads/${ID}`, async ({ request }) => {
      await note(request);
      return HttpResponse.json({ ...thread, work: { copy: false, pr: "" }, rev: 5 });
    }),
    http.post(`/api/chat/threads/${ID}/deliver`, async ({ request }) => {
      await note(request);
      return HttpResponse.json({ url: PR });
    }),
    http.delete(`/api/chat/threads/${ID}/work`, async ({ request }) => {
      await note(request);
      return HttpResponse.json({ ...thread, work: { copy: false, pr: "" }, rev: 5 });
    }),
  );
  const client = createAppQueryClient({ onUnauthorized: () => undefined });
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: "/chat", element: <ChatView /> }, { path: "/chat/:threadId", element: <ChatView /> }] }],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

const working = (more: Partial<ChatThread> = {}): ChatThread => ({ ...base, work: { copy: true, pr: "" }, ...more });
const button = (name: string) => screen.findByRole("button", { name });
const permission = () => screen.findByRole("combobox", { name: "Permiso" });
const seeChanges = async () => userEvent.click(await button("Ver cambios"));

describe("an agent that changes code", () => {
  beforeEach(() => {
    sent = [];
    patch = added("src/hola.py", "print('hola')");
    localStorage.clear();
    vi.stubGlobal("EventSource", class { readyState = 1; addEventListener() {} removeEventListener() {} close() {} });
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("only reads unless the person says otherwise, each time", async () => {
    open("/chat/nuevo");
    expect(await permission()).toHaveValue("read");
    expect(screen.queryByText(/copia aparte/)).toBeNull();
    await userEvent.type(screen.getByRole("textbox", { name: "Mensaje" }), "hola");
    await userEvent.selectOptions(await permission(), "work");
    expect(screen.getByText(/Edita y ejecuta órdenes en una copia aparte/)).toBeInTheDocument();
    // Another agent that cannot is not sent it, whatever was chosen before.
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Agente" }), "Otro");
    expect(screen.queryByRole("combobox", { name: "Permiso" })).toBeNull();
    await userEvent.click(await button("Enviar"));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body).toMatchObject({ agent: "otro", works: false });
  });

  it("starts a thread that works", async () => {
    open("/chat/nuevo");
    await userEvent.selectOptions(await permission(), "work");
    await userEvent.type(screen.getByRole("textbox", { name: "Mensaje" }), "hola");
    await userEvent.click(await button("Enviar"));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body).toMatchObject({ agent: "claude", works: true });
  });

  it("lets a thread that already exists, and never takes it back", async () => {
    open(`/chat/${ID}`);
    await userEvent.click(await button("Opciones del hilo"));
    await userEvent.selectOptions(await permission(), "work");
    await userEvent.click(await button("Guardar"));
    await waitFor(() => expect(sent.map(({ body }) => body)).toEqual([{ works: true }]));
    await userEvent.click(await button("Opciones del hilo"));
    await screen.findByRole("textbox", { name: "Nombre" });
    expect(screen.queryByRole("combobox", { name: "Permiso" })).toBeNull();
    // It has not begun a copy: there is nothing to see.
    expect(screen.queryByRole("button", { name: "Ver cambios" })).toBeNull();
  });

  it("does not offer it with a service of before, nor while it answers", async () => {
    open(`/chat/${ID}`, working({ status: "running" }), false);
    expect(await button("Ver cambios")).toBeDisabled();
    await userEvent.click(await button("Opciones del hilo"));
    await screen.findByRole("textbox", { name: "Nombre" });
    expect(screen.queryByRole("combobox", { name: "Permiso" })).toBeNull();
  });

  it("shows the changes and proposes exactly those", async () => {
    open(`/chat/${ID}`, working());
    await seeChanges();
    expect(await screen.findByText("print('hola')")).toBeInTheDocument();
    expect(screen.getByText(/Nada llega a tu proyecto hasta que fusiones/)).toBeInTheDocument();
    expect(screen.queryByRole("note")).toBeNull();
    const title = screen.getByRole("textbox", { name: "Título del PR" });
    expect(title).toHaveValue("Arregla el saludo");
    await userEvent.clear(title);
    expect(await button("Crear PR")).toBeDisabled();
    await userEvent.type(title, "Saluda ");
    await userEvent.click(await button("Crear PR"));
    expect(await screen.findByRole("link", { name: "Ver el PR en GitHub" })).toHaveAttribute("href", PR);
    expect(sent).toEqual([
      { method: "POST", path: `/api/chat/threads/${ID}/deliver`, body: { mark: "b".repeat(64), title: "Saluda" } },
    ]);
    expect(await button("Actualizar PR")).toBeEnabled();
  });

  it("reads them again when they are no longer those, and says it", async () => {
    open(`/chat/${ID}`, working({ work: { copy: true, pr: PR } }));
    server.use(
      http.post(`/api/chat/threads/${ID}/deliver`, () => {
        patch = added("src/hola.py", "print('otra cosa')");
        return HttpResponse.json({ detail: "Los cambios ya no son los que has visto." }, { status: 409 });
      }),
    );
    await seeChanges();
    await screen.findByText("print('hola')");
    await userEvent.click(await button("Actualizar PR"));
    expect(await screen.findByText("Los cambios ya no son los que has visto.")).toBeInTheDocument();
    expect(await screen.findByText("print('otra cosa')")).toBeInTheDocument();
  });

  it("warns of what GitHub runs by itself", async () => {
    patch = added("src/hola.py", "x") + added(".github/workflows/x.yml", "on: push");
    open(`/chat/${ID}`, working());
    await seeChanges();
    expect(await screen.findByRole("note")).toHaveTextContent("Cambia la automatización de GitHub");
  });

  it("says when a file becomes a link or a program", async () => {
    patch = "diff --git a/entra.sh b/entra.sh\nold mode 100644\nnew mode 100755\n";
    open(`/chat/${ID}`, working());
    await seeChanges();
    expect(await screen.findByRole("button", { name: /entra\.sh.*ejecutable/ })).toBeInTheDocument();
  });

  it("discards only after asking", async () => {
    open(`/chat/${ID}`, working());
    await seeChanges();
    await userEvent.click(await button("Descartar"));
    const asked = await screen.findByRole("dialog", { name: "¿Descartar los cambios?" });
    await userEvent.click(within(asked).getByRole("button", { name: "Cancelar" }));
    expect(sent).toEqual([]);
    await userEvent.click(await button("Descartar"));
    await userEvent.click(await button("Descartar"));
    await waitFor(() => expect(sent.map(({ method }) => method)).toEqual(["DELETE"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("says why there is nothing to see", async () => {
    patch = "";
    open(`/chat/${ID}`, working());
    await seeChanges();
    expect(await screen.findByText("El agente no ha cambiado nada")).toBeInTheDocument();
    expect(await button("Crear PR")).toBeDisabled();
    expect(await button("Descartar")).toBeEnabled();
  });

  it("can be discarded when there is too much to be shown", async () => {
    open(`/chat/${ID}`, working());
    server.use(
      http.get(`/api/chat/threads/${ID}/changes`, () =>
        HttpResponse.json({ detail: "Hay demasiados cambios." }, { status: 409 })),
    );
    await seeChanges();
    expect(await screen.findByText("Hay demasiados cambios.")).toBeInTheDocument();
    expect(await button("Crear PR")).toBeDisabled();
    expect(await button("Descartar")).toBeEnabled();
  });
});

describe("the names of the files", () => {
  it("are known when they have spaces and nothing else says them", () => {
    const text = [
      "diff --git a/con espacio.bin b/con espacio.bin\nnew file mode 100644\nindex 0..1\nGIT binary patch\nliteral 1\nx\n",
      "diff --git a/vac io b/vac io\nnew file mode 100644\nindex 0..1\n",
    ].join("");
    expect(parseUnifiedDiff(text).files.map(({ displayPath, binary }) => [displayPath, binary])).toEqual([
      ["con espacio.bin", true],
      ["vac io", false],
    ]);
  });

  it("go with what changes in them besides their text", () => {
    const text = [
      "diff --git a/a b/a\nnew file mode 120000\n--- /dev/null\n+++ b/a\n@@ -0,0 +1 @@\n+/etc/passwd\n",
      "diff --git a/b b/b\nold mode 100755\nnew mode 100644\n",
      "diff --git a/c b/c\nnew file mode 100755\nindex 0..1\n",
      "diff --git a/e b/e\nindex 0..1 120000\n--- a/e\n+++ b/e\n@@ -1 +1 @@\n-x\n+/etc/passwd\n",
      "diff --git a/d b/d\nnew file mode 100644\n--- /dev/null\n+++ b/d\n@@ -0,0 +1 @@\n+new mode 100755\n",
    ].join("");
    expect(parseUnifiedDiff(text).files.map(({ mode }) => mode)).toEqual([
      "enlace",
      "ya no ejecutable",
      "ejecutable",
      "enlace",
      undefined,
    ]);
  });
});
