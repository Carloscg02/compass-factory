import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import { arrangedLabel, nextLabel, repeatLabel } from "@/features/chat/schedule";
import type { ChatSchedule, ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const ID = "a".repeat(32);
const daily: ChatSchedule = {
  every: "day", at: "07:00", day: 0, zone: "Europe/Madrid", text: "Resume las noticias.", paused: false, next_at: 1798437600,
};
const thread: ChatThread = {
  id: ID, title: "Noticias", agent: "claude", repo: "demo", status: "idle", rev: 4, updated_at: 1, about: null, schedule: null,
};
const item = { thread_id: ID, rev: 3, status: "done", client_id: null, created_at: 1798437600 };
const items = [
  { ...item, id: "u", pos: 1, kind: "user", body: "Resume las noticias.", data: { scheduled: true } },
  { ...item, id: "n", pos: 2, kind: "note", body: "", data: { reason: "missed", detail: "Sin cuenta." } },
];
let sent: { method: string; body: unknown }[];

function open(path: string, shown = thread, meta: object = { schedules: true, waits: true }, page: unknown[] = items) {
  const note = async ({ request }: { request: Request }) => {
    const text = await request.text();
    sent.push({ method: `${request.method} ${new URL(request.url).pathname.split("/").at(-1)}`, body: text && JSON.parse(text) });
    return HttpResponse.json(shown, { status: 201 });
  };
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () =>
      HttpResponse.json({ agents: [{ name: "claude", label: "Claude", works: true }], repos: ["demo"], general: true, ...meta })),
    http.get("/api/chat/accounts", () => HttpResponse.json([])),
    http.get("/api/chat/agents/:name/choices", () => HttpResponse.json([])),
    http.get("/api/chat/threads", () => HttpResponse.json([shown])),
    http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ thread: shown, items: page, more: false, rev: 4 })),
    http.post("/api/chat/threads", note),
    http.post(`/api/chat/threads/${ID}/schedule`, note),
    http.delete(`/api/chat/threads/${ID}/schedule`, note),
    http.post(`/api/chat/threads/${ID}/now`, note),
    http.patch(`/api/chat/threads/${ID}`, note),
  );
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: "/chat", element: <ChatView /> }, { path: "/chat/:threadId", element: <ChatView /> }] }],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={createAppQueryClient({ onUnauthorized: () => undefined })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

async function options() {
  await userEvent.click(await screen.findByRole("button", { name: "Opciones del hilo" }));
  return within(await screen.findByRole("dialog", { name: "Opciones del hilo" }));
}

describe("a thread that repeats", () => {
  beforeEach(() => {
    sent = [];
    localStorage.clear();
    vi.stubGlobal("EventSource", class { readyState = 1; addEventListener() {} removeEventListener() {} close() {} });
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("is chosen when it begins, and then it cannot change code", async () => {
    open("/chat/nuevo");
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByRole("combobox", { name: "Repetir" }), "week");
    expect(screen.queryByRole("combobox", { name: "Permiso" })).toBeNull();
    // They would be asked for ever with one tap.
    expect(screen.queryByRole("list", { name: "Preguntas rápidas" })).toBeNull();
    await user.selectOptions(screen.getByRole("combobox", { name: "Día" }), "4");
    fireEvent.change(screen.getByLabelText("Hora"), { target: { value: "" } });
    await user.type(screen.getByRole("textbox", { name: "Mensaje" }), "Resume las noticias.");
    expect(screen.getByRole("button", { name: "Enviar" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Hora"), { target: { value: "08:30" } });
    expect(screen.getByText(/Cada viernes, 08:30\. Se hará a esa hora, y al enviarlo podrás hacerla ya\./)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    expect(sent[0].body).toMatchObject({ works: false, schedule: { every: "week", at: "08:30", day: 4, zone } });
  });

  it("keeps the hour when only the days change, and starts each hour at this minute", async () => {
    open("/chat/nuevo");
    const user = userEvent.setup();
    const every = await screen.findByRole("combobox", { name: "Repetir" });
    await user.selectOptions(every, "day");
    fireEvent.change(screen.getByLabelText("Hora"), { target: { value: "09:15" } });
    await user.selectOptions(every, "weekdays");
    expect(screen.getByLabelText("Hora")).toHaveValue("09:15");
    await user.selectOptions(every, "hour");
    expect(screen.queryByLabelText("Hora")).toBeNull();
    expect(screen.getByText(/Cada hora, en el minuto \d\d\./)).toBeInTheDocument();
    await user.selectOptions(every, "");
    expect(screen.getByRole("combobox", { name: "Permiso" })).toBeInTheDocument();
  });

  it("says when it repeats, what was sent by itself and what could not be done", async () => {
    open(`/chat/${ID}`, { ...thread, schedule: daily });
    expect(await screen.findByText(/^Tarea periódica · /)).toBeInTheDocument();
    expect(screen.getByText(/no se pudo hacer\. Sin cuenta\./)).toBeInTheDocument();
    expect(screen.getAllByText(/Cada día, 07:00/).length).toBeGreaterThan(0);
  });

  it("says that a failure will be tried again, and which was the second try", async () => {
    server.resetHandlers();
    const failed = { ...item, id: "e", pos: 3, kind: "end", body: "", status: "failed", data: { reason: "silent", retry: true } };
    const second = { ...item, id: "s", pos: 4, kind: "user", body: "Otra vez.", data: { scheduled: true, retry: true } };
    items.push(failed as never, second as never);
    open(`/chat/${ID}`, { ...thread, schedule: daily });
    expect(await screen.findByText("kband lo intentará otra vez en un minuto.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
    expect(screen.getByText(/^Tarea periódica · Segundo intento · /)).toBeInTheDocument();
    items.splice(2);
  });

  describe("just arranged", () => {
    const { every, at, day, zone, next_at } = daily;
    const arranged = [
      { ...items[0], data: { arranged: true } },
      { ...items[1], data: { reason: "arranged", schedule: { every, at, day, zone, next_at } } },
    ];
    const show = (shown: ChatThread, page: unknown[] = arranged) => open(`/chat/${ID}`, shown, undefined, page);
    const button = () => screen.queryByRole("button", { name: "Hacerla ahora" });

    it("says when it will be done, and does it before if asked, once", async () => {
      show({ ...thread, schedule: daily });
      expect(await screen.findByText(/^Programada: cada día, 07:00\. La primera vez, el .*\d\d:\d\d.*\.$/)).toBeInTheDocument();
      expect(screen.queryByText(/^Tarea periódica · /)).toBeNull();
      let failed = false;
      const keys: string[] = [];
      server.use(
        http.post(`/api/chat/threads/${ID}/now`, async ({ request }) => {
          keys.push(((await request.json()) as { client_id: string }).client_id);
          if (failed) return HttpResponse.json(items[0], { status: 202 });
          failed = true;
          return HttpResponse.json({ detail: "Ya hay otra respuesta en marcha." }, { status: 429 });
        }),
      );
      await userEvent.click(button()!);
      expect(await screen.findByText("Ya hay otra respuesta en marcha.")).toBeInTheDocument();
      await userEvent.click(button()!);
      await waitFor(() => expect(keys).toHaveLength(2));
      expect(keys[0]).toBe(keys[1]);
      await waitFor(() => expect(button()).toBeDisabled());
    });

    it("says that it is in pause, or that it no longer repeats", () => {
      const { every, at, day, zone } = daily;
      expect(arrangedLabel({ every, at, day, zone, next_at: null })).toBe("Programada: cada día, 07:00. Está en pausa.");
      expect(arrangedLabel(null)).toBe("Esta tarea ya no se repite.");
    });

    it("can also be done later from its options, with what is saved", async () => {
      show({ ...thread, schedule: daily }, [...arranged, { ...items[0], id: "z", pos: 3 }]);
      const sheet = await options();
      await userEvent.type(sheet.getByRole("textbox", { name: "Qué hacer cada vez" }), "!");
      expect(sheet.queryByRole("button", { name: "Hacerla ahora" })).toBeNull();
      await userEvent.type(sheet.getByRole("textbox", { name: "Qué hacer cada vez" }), "{Backspace}");
      await userEvent.type(sheet.getByRole("textbox", { name: "Nombre" }), "!");
      expect(sheet.queryByRole("button", { name: "Hacerla ahora" })).toBeNull();
      await userEvent.type(sheet.getByRole("textbox", { name: "Nombre" }), "{Backspace}");
      await userEvent.click(sheet.getByRole("button", { name: "Hacerla ahora" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(sent.map(({ method }) => method)).toEqual(["POST now"]);
    });

    it.each([
      ["it is working", { ...thread, schedule: daily, status: "running" as const }, arranged],
      ["it no longer repeats", thread, arranged],
      ["it has been done", { ...thread, schedule: daily }, [...arranged, { ...items[0], id: "z", pos: 3 }]],
    ])("does not offer it when %s", async (_why, shown, page) => {
      show(shown, page);
      expect(await screen.findByText(/^Programada: /)).toBeInTheDocument();
      expect(button()).toBeNull();
    });
  });

  it("says the truth with a service that also does it at once", async () => {
    open("/chat/nuevo", thread, { schedules: true });
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Repetir" }), "day");
    expect(screen.getByText(/La primera vez, en cuanto lo envíes/)).toBeInTheDocument();
  });

  it("is paused and changed from its options", async () => {
    open(`/chat/${ID}`, { ...thread, schedule: daily });
    const sheet = await options();
    expect(sheet.getByText(/Próxima vez: /)).toBeInTheDocument();
    expect(sheet.queryByRole("combobox", { name: "Permiso" })).toBeNull();
    const errand = sheet.getByRole("textbox", { name: "Qué hacer cada vez" });
    await userEvent.clear(errand);
    expect(sheet.getByRole("button", { name: "Guardar" })).toBeDisabled();
    await userEvent.type(errand, "Otra cosa");
    await userEvent.click(sheet.getByRole("switch", { name: "En pausa" }));
    await userEvent.click(sheet.getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    const rule = { every: "day", at: "07:00", day: 0, zone: "Europe/Madrid" };
    expect(sent[0]).toEqual({ method: "POST schedule", body: { ...rule, text: "Otra cosa", paused: true } });
  });

  it("stops repeating before it is let to change code", async () => {
    open(`/chat/${ID}`, { ...thread, schedule: daily });
    const sheet = await options();
    await userEvent.selectOptions(sheet.getByRole("combobox", { name: "Repetir" }), "");
    await userEvent.selectOptions(sheet.getByRole("combobox", { name: "Permiso" }), "work");
    await userEvent.click(sheet.getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(sent.map(({ method }) => method)).toEqual(["DELETE schedule", `PATCH ${ID}`]));
  });

  it("is not touched when only the name is changed", async () => {
    open(`/chat/${ID}`, { ...thread, schedule: daily });
    const sheet = await options();
    await userEvent.type(sheet.getByRole("textbox", { name: "Nombre" }), " de hoy");
    await userEvent.click(sheet.getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(sent.map(({ method }) => method)).toEqual([`PATCH ${ID}`]));
  });

  it("is not offered by an older service, nor in a thread that changes code", async () => {
    open("/chat/nuevo", thread, {});
    expect(await screen.findByRole("combobox", { name: "Permiso" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Repetir" })).toBeNull();
  });

  it("is said in words, with the zone only when it is another one", () => {
    expect(repeatLabel({ ...daily, every: "weekdays" })).toBe("De lunes a viernes, 07:00");
    expect(repeatLabel({ ...daily, every: "week", day: 2 })).toBe("Cada miércoles, 07:00");
    expect(nextLabel({ next_at: null, zone: "UTC" })).toBe("En pausa");
    const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
    expect(nextLabel({ next_at: 1798437600, zone: here })).not.toContain("(");
    expect(nextLabel({ next_at: 1798437600, zone: "Asia/Tokyo" })).toMatch(/15:00 \(Asia\/Tokyo\)$/);
  });
});
