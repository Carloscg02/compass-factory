import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import { reloadImages, shrink } from "@/features/chat/images";
import type { ChatItem, ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const ID = "a".repeat(32);
const THREAD: ChatThread = {
  id: ID, title: "Hilo", agent: "opencode", repo: "demo", status: "idle", rev: 4, updated_at: 1, about: null,
};
const image = (n: number) => String(n).padStart(32, "0");
const item = (pos: number, fields: Partial<ChatItem>): ChatItem => ({
  id: `item-${pos}`, pos, rev: pos, kind: "text", body: "", status: "done", client_id: null, thread_id: ID, data: {}, ...fields,
});

class FakeEventSource {
  readyState = 1;
  addEventListener() {}
  removeEventListener() {}
  close() {}
}

interface Sent {
  text: string;
  images: string[];
  client_id: string;
}
let sent: Sent[];
let uploads: { type: string | null }[];
let canvases: { width: number; height: number }[];
let sizes: Record<string, [number, number]>;
/** The bytes of the picture for each quality. */
let weight: (quality: number) => number;

function serve(items: ChatItem[] = [], agent: object = { images: true }) {
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () =>
      HttpResponse.json({ agents: [{ name: "opencode", label: "opencode", ...agent }], repos: ["demo"] })),
    http.get("/api/chat/threads", () => HttpResponse.json([THREAD])),
    http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ thread: THREAD, items, more: false, rev: 4 })),
    http.post("/api/chat/images", ({ request }) => {
      uploads.push({ type: request.headers.get("content-type") });
      return HttpResponse.json({ id: image(uploads.length) }, { status: 201 });
    }),
    http.post(`/api/chat/threads/${ID}/messages`, async ({ request }) => {
      const body = (await request.json()) as Sent;
      sent.push(body);
      return HttpResponse.json(
        item(9 + sent.length, { kind: "user", body: body.text, client_id: body.client_id, data: { images: body.images } }),
        { status: 202 },
      );
    }),
  );
}

function open(path = `/chat/${ID}`) {
  const queryClient = createAppQueryClient({ onUnauthorized: () => undefined });
  queryClient.setDefaultOptions({ queries: { retry: false } });
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: "/chat", element: <ChatView /> }, { path: "/chat/:threadId", element: <ChatView /> }] }],
    { initialEntries: [path] },
  );
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

const picture = (name = "foto.png") => new File([name], name, { type: "image/png" });
const pick = async (...files: File[]) => fireEvent.change(await screen.findByTestId("image-picker"), { target: { files } });
const attached = () => within(screen.getByRole("list", { name: "Imágenes adjuntas" })).getAllByRole("img").map((e) => e.getAttribute("src"));
const sendButton = () => screen.getByRole("button", { name: "Enviar" });

describe("images in the chat", () => {
  beforeEach(() => {
    [sent, uploads, canvases, sizes, weight] = [[], [], [], {}, () => 1000];
    localStorage.clear();
    reloadImages();
    vi.stubGlobal("EventSource", FakeEventSource);
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("createImageBitmap", async (file: File) => {
      if (file.name === "rota.png") throw new Error("not an image");
      const [width, height] = sizes[file.name] ?? [100, 200];
      return { width, height, close() {} };
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({ fillRect() {}, drawImage() {} } as never);
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(function (this: HTMLCanvasElement, done, type, quality) {
      canvases.push({ width: this.width, height: this.height });
      done(new Blob(["x".repeat(weight(quality as number))], { type }));
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("sends them with a message, or alone, and shows them in it", async () => {
    serve();
    open();
    await pick(picture(), picture("otra.png"));
    await waitFor(() => expect(attached()).toEqual([`/api/chat/images/${image(1)}`, `/api/chat/images/${image(2)}`]));
    expect(uploads).toEqual([{ type: "image/jpeg" }, { type: "image/jpeg" }]);
    await userEvent.click(screen.getByRole("button", { name: "Quitar imagen 1" }));
    await userEvent.click(sendButton());
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ text: "", images: [image(2)] });
    expect(screen.queryByRole("list", { name: "Imágenes adjuntas" })).toBeNull();
    const talk = screen.getByRole("list", { name: "Conversación" });
    await userEvent.click(await within(talk).findByRole("button", { name: "Ver imagen 1" }));
    expect(screen.getByAltText("Imagen ampliada")).toHaveAttribute("src", `/api/chat/images/${image(2)}`);
  });

  it("cannot be sent while one is still uploading", async () => {
    serve();
    let finish = () => {};
    server.use(http.post("/api/chat/images", async () => {
      await new Promise<void>((resolve) => (finish = resolve));
      return HttpResponse.json({ id: image(1) }, { status: 201 });
    }));
    open();
    await userEvent.type(await screen.findByRole("textbox", { name: "Mensaje" }), "mira");
    await pick(picture());
    expect(await screen.findByLabelText("Subiendo imagen")).toBeInTheDocument();
    expect(sendButton()).toBeDisabled();
    await waitFor(() => {
      finish();
      expect(sendButton()).toBeEnabled();
    });
  });

  it("keeps them after a reload, and what fails says why", async () => {
    serve();
    const { unmount } = open();
    await pick(picture(), picture("rota.png"));
    expect(await screen.findByText(/No se pudo leer la imagen/)).toBeInTheDocument();
    await waitFor(() => expect(attached()).toHaveLength(1));
    unmount();
    reloadImages();
    open();
    await waitFor(() => expect(attached()).toEqual([`/api/chat/images/${image(1)}`]));
    server.use(http.post("/api/chat/images", () => HttpResponse.json({ detail: "No caben más." }, { status: 409 })));
    await pick(picture());
    expect(await screen.findByText(/No caben más\. No se ha adjuntado/)).toBeInTheDocument();
    expect(attached()).toHaveLength(1);
  });

  it("takes four and says so", async () => {
    serve();
    open();
    await pick(...Array.from({ length: 5 }, (_, n) => picture(`${n}.png`)));
    expect(await screen.findByText(/Caben 4 imágenes/)).toBeInTheDocument();
    await waitFor(() => expect(attached()).toHaveLength(4));
    await pick(picture());
    expect(uploads).toHaveLength(4);
  });

  it("a message that did not arrive keeps them, to send again or to edit", async () => {
    serve();
    server.use(http.post(`/api/chat/threads/${ID}/messages`, async ({ request }) => {
      sent.push((await request.json()) as Sent);
      return HttpResponse.error();
    }));
    const { unmount } = open();
    await pick(picture());
    await waitFor(() => expect(attached()).toHaveLength(1));
    await userEvent.type(screen.getByRole("textbox", { name: "Mensaje" }), "mira");
    await userEvent.click(sendButton());
    await screen.findByText(/No hay conexión/);
    unmount();
    reloadImages();
    open();
    await userEvent.click(await screen.findByRole("button", { name: "Reenviar" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toEqual(sent[0]);
    expect(sent[1].images).toEqual([image(1)]);
    await userEvent.click(await screen.findByRole("button", { name: "Editar" }));
    expect(screen.getByRole("textbox", { name: "Mensaje" })).toHaveValue("mira");
    expect(attached()).toEqual([`/api/chat/images/${image(1)}`]);
  });

  it("editing one that did not arrive keeps every image, and the person chooses which go", async () => {
    serve();
    localStorage.setItem(`kband.chat.images.${ID}`, [5, 6, 7, 8].map(image).join(" "));
    server.use(http.post(`/api/chat/threads/${ID}/messages`, () => HttpResponse.error(), { once: true }));
    const { unmount } = open();
    await waitFor(() => expect(attached()).toHaveLength(4));
    await waitFor(() => expect(sendButton()).toBeEnabled());
    await userEvent.click(sendButton());
    await screen.findByText(/No hay conexión/);
    await pick(picture("a.png"), picture("b.png"));
    await waitFor(() => expect(attached()).toHaveLength(2));
    await userEvent.click(screen.getByRole("button", { name: "Editar" }));
    expect(attached()).toHaveLength(6);
    expect(screen.getByText("Caben 4 imágenes en un mensaje. Quita 2 para enviarlo.")).toBeInTheDocument();
    expect(sendButton()).toBeDisabled();
    unmount();
    reloadImages();
    open();
    await waitFor(() => expect(attached()).toHaveLength(6));
    await userEvent.click(screen.getByRole("button", { name: "Quitar imagen 1" }));
    expect(screen.getByText("Caben 4 imágenes en un mensaje. Quita 1 para enviarlo.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Quitar imagen 1" }));
    await userEvent.click(sendButton());
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(new Set(sent[0].images).size).toBe(4);
  });

  it("counts the ones on their way", async () => {
    serve();
    const finish: (() => void)[] = [];
    server.use(http.post("/api/chat/images", async () => {
      await new Promise<void>((resolve) => finish.push(resolve));
      uploads.push({ type: null });
      return HttpResponse.json({ id: image(uploads.length) }, { status: 201 });
    }));
    open();
    await pick(picture(), picture(), picture());
    await pick(picture(), picture());
    expect(await screen.findByText(/Caben 4 imágenes/)).toBeInTheDocument();
    for (let n = 1; n <= 4; n++) {
      await waitFor(() => expect(finish.length).toBeGreaterThan(0));
      expect(sendButton()).toBeDisabled();
      finish.shift()?.();
      await waitFor(() => expect(uploads).toHaveLength(n));
    }
    await waitFor(() => expect(sendButton()).toBeEnabled());
    expect(attached()).toHaveLength(4);
  });

  it("does not say that an agent cannot see before knowing it", async () => {
    localStorage.setItem(`kband.chat.images.${ID}`, image(3));
    serve();
    server.use(http.get("/api/chat/meta", () => HttpResponse.json({ detail: "No." }, { status: 503 })));
    open();
    expect(await screen.findByText("Comprobando si el agente ve imágenes…")).toBeInTheDocument();
    expect(screen.queryByText(/no puede ver imágenes/)).toBeNull();
    expect(sendButton()).toBeDisabled();
  });

  it("does not send them again to an older service, which would lose them in silence", async () => {
    serve([
      item(1, { kind: "user", body: "mira", data: { images: [image(7)] } }),
      item(2, { kind: "end", status: "failed", data: { reason: "silent" } }),
    ], {});
    const { unmount } = open();
    await screen.findByText("mira");
    await waitFor(() => expect(sendButton()).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
    unmount();
    localStorage.setItem(`kband.chat.outgoing.${ID}`, JSON.stringify({ clientId: "c", text: "mira", images: [image(5)] }));
    open();
    expect(await screen.findByRole("button", { name: "Reenviar" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Editar" })).toBeEnabled();
  });

  it("asking again after a failure shows them again", async () => {
    serve([
      item(1, { kind: "user", data: { images: [image(7)] } }),
      item(2, { kind: "end", status: "failed", data: { reason: "silent" } }),
    ]);
    open();
    await userEvent.click(await screen.findByRole("button", { name: "Reintentar" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ text: "", images: [image(7)] });
  });

  it("starts a thread with them, once even if the answer is lost", async () => {
    serve();
    const created: Sent[] = [];
    server.use(http.post("/api/chat/threads", async ({ request }) => {
      created.push((await request.json()) as Sent);
      return created.length === 1 ? HttpResponse.error() : HttpResponse.json(THREAD, { status: 201 });
    }));
    open("/chat/nuevo");
    await pick(picture());
    await waitFor(() => expect(attached()).toHaveLength(1));
    await userEvent.click(sendButton());
    await screen.findByText(/No hay conexión/);
    expect(attached()).toHaveLength(1);
    await userEvent.click(sendButton());
    await waitFor(() => expect(created).toHaveLength(2));
    expect(created[1]).toEqual(created[0]);
    await waitFor(() => expect(localStorage.getItem("kband.chat.images.new")).toBeNull());
  });

  it("a new thread is another one with other images, and keeps what was attached meanwhile", async () => {
    serve();
    const created: Sent[] = [];
    let finish = () => {};
    server.use(http.post("/api/chat/threads", async ({ request }) => {
      created.push((await request.json()) as Sent);
      if (created.length === 1) return HttpResponse.error();
      await new Promise<void>((resolve) => (finish = resolve));
      return HttpResponse.json(THREAD, { status: 201 });
    }));
    open("/chat/nuevo");
    await userEvent.type(await screen.findByRole("textbox", { name: "Mensaje" }), "mira");
    await pick(picture());
    await waitFor(() => expect(sendButton()).toBeEnabled());
    await userEvent.click(sendButton());
    await screen.findByText(/No hay conexión/);
    await pick(picture());
    await waitFor(() => expect(attached()).toHaveLength(2));
    await userEvent.click(sendButton());
    await waitFor(() => expect(created).toHaveLength(2));
    expect(created[1].client_id).not.toBe(created[0].client_id);
    await pick(picture());
    await waitFor(() => expect(attached()).toHaveLength(3));
    finish();
    await waitFor(() => expect(localStorage.getItem("kband.chat.images.new")).toBe(image(3)));
  });

  it("a quick question leaves them where they are", async () => {
    serve();
    const created: Sent[] = [];
    server.use(http.post("/api/chat/threads", async ({ request }) => {
      created.push((await request.json()) as Sent);
      return HttpResponse.json(THREAD, { status: 201 });
    }));
    open("/chat/nuevo");
    await pick(picture());
    await waitFor(() => expect(attached()).toHaveLength(1));
    await userEvent.click(screen.getByRole("button", { name: "¿Cómo va todo?" }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0].images).toEqual([]);
    expect(localStorage.getItem("kband.chat.images.new")).toBe(image(1));
  });

  it("a deleted thread hands over also those of a message that did not arrive", async () => {
    serve();
    localStorage.setItem(`kband.chat.outgoing.${ID}`, JSON.stringify({ clientId: "c", text: "mira", images: [image(5)] }));
    server.use(http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ detail: "No existe." }, { status: 404 })));
    open();
    await userEvent.click(await screen.findByRole("link", { name: "Seguir en un hilo nuevo" }));
    await waitFor(() => expect(attached()).toEqual([`/api/chat/images/${image(5)}`]));
  });

  it("a deleted thread hands them over to a new one", async () => {
    serve();
    localStorage.setItem(`kband.chat.images.${ID}`, image(3));
    server.use(http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ detail: "No existe." }, { status: 404 })));
    open();
    await userEvent.click(await screen.findByRole("link", { name: "Seguir en un hilo nuevo" }));
    await waitFor(() => expect(attached()).toEqual([`/api/chat/images/${image(3)}`]));
    expect(localStorage.getItem(`kband.chat.images.${ID}`)).toBeNull();
  });

  it("offers nothing to an agent that cannot see, or to an older service", async () => {
    localStorage.setItem(`kband.chat.images.${ID}`, image(3));
    serve([], {});
    open();
    expect(await screen.findByText(/no puede ver imágenes/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Adjuntar imágenes" })).toBeNull();
    await userEvent.type(screen.getByRole("textbox", { name: "Mensaje" }), "mira");
    expect(sendButton()).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Quitar imagen 1" }));
    expect(sendButton()).toBeEnabled();
  });

  it("pastes a capture, but the text of a document stays text", async () => {
    serve();
    open();
    await screen.findByTestId("image-picker");
    const box = screen.getByRole("textbox", { name: "Mensaje" });
    fireEvent.paste(box, { clipboardData: { files: [picture()], getData: () => "texto" } });
    fireEvent.paste(box, { clipboardData: { files: [], getData: () => "" } });
    expect(uploads).toHaveLength(0);
    fireEvent.paste(box, { clipboardData: { files: [picture()], getData: () => "" } });
    await waitFor(() => expect(attached()).toHaveLength(1));
  });

  it("says which model goes on with the thread", async () => {
    serve([item(1, { kind: "note", data: { reason: "sees", model: "opencode/hy4-flash-free" } })]);
    open();
    expect(await screen.findByText("Este hilo sigue con hy4-flash-free, un modelo que ve imágenes.")).toBeInTheDocument();
  });

  it("says when there is none that can see", async () => {
    serve([item(1, { kind: "note", data: { reason: "sees", model: null } })]);
    open();
    expect(await screen.findByText(/no hay un modelo que vea las imágenes de este hilo/)).toBeInTheDocument();
  });

  it("puts white behind what is transparent", async () => {
    const drawn: string[] = [];
    const paper = {
      fillStyle: "",
      fillRect: (...area: number[]) => drawn.push(`${paper.fillStyle} ${area.join()}`),
      drawImage: () => drawn.push("image"),
    };
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(paper as never);
    await shrink(picture());
    expect(drawn).toEqual(["white 0,0,100,200", "image"]);
  });

  it("makes them smaller without losing the letters of a long capture", async () => {
    sizes = { "movil.png": [1080, 2340], "foto.jpg": [4000, 3000], "larga.png": [1170, 9000], "icono.png": [20, 10] };
    for (const name of Object.keys(sizes)) await shrink(picture(name));
    expect(canvases[0].width).toBeGreaterThan(1070);
    expect(canvases[1].width * canvases[1].height).toBeLessThan(2_510_000);
    expect(canvases[2].width).toBeGreaterThan(550);
    expect(canvases[3]).toEqual({ width: 20, height: 10 });
    weight = (quality) => quality * 2_000_000;
    expect((await shrink(picture())).size).toBe(1_200_000);
    weight = () => 1_400_001;
    await expect(shrink(picture())).rejects.toThrow();
  });
});
