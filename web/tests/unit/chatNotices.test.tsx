import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { Notices } from "@/features/chat/Notices";
import { ThreadStore } from "@/features/chat/threadStore";
import { server } from "./msw/server";
import workerCode from "../../public/push-sw.js?raw";

const KEY = "BAEC";
const ENDPOINT = "https://web.push.apple.com/x";

/** The part of a browser that receives notices. */
function browser(options: { permission?: string; waiting?: boolean; answer?: string } = {}) {
  let current: object | null = null;
  const subscribe = vi.fn(({ applicationServerKey }: { applicationServerKey: string }) => {
    const bytes = Uint8Array.from(atob(applicationServerKey), (char) => char.charCodeAt(0));
    current = {
      endpoint: ENDPOINT,
      options: { applicationServerKey: bytes.buffer },
      unsubscribe: () => {
        current = null;
        return Promise.resolve(true);
      },
    };
    return Promise.resolve(current);
  });
  const registration = {
    waiting: options.waiting ? {} : null,
    pushManager: { subscribe, getSubscription: () => Promise.resolve(current) },
  };
  const Notification = {
    permission: options.permission ?? "default",
    requestPermission: vi.fn(() => {
      Notification.permission = options.answer ?? "granted";
      return Promise.resolve(Notification.permission);
    }),
  };
  vi.stubGlobal("Notification", Notification);
  vi.stubGlobal("PushManager", class {});
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { ready: Promise.resolve(registration), getRegistration: () => Promise.resolve(registration) },
  });
  return { subscribe, Notification, subscribed: () => current !== null, subscribeNow: subscribe };
}

let told: { endpoint: string; enabled: boolean; test?: boolean }[];

function open(meta: object = { push_key: KEY }) {
  server.use(
    http.get("/api/chat/meta", () => HttpResponse.json({ agents: [], repos: [], ...meta })),
    http.post("/api/chat/devices", async ({ request }) => {
      told.push((await request.json()) as (typeof told)[number]);
      return new HttpResponse(null, { status: 204 });
    }),
  );
  const client = createAppQueryClient({ onUnauthorized: () => undefined });
  render(
    <QueryClientProvider client={client}>
      <Notices />
    </QueryClientProvider>,
  );
}
const bell = (name = "Avisos") => screen.findByRole("button", { name });

describe("notices", () => {
  beforeEach(() => {
    told = [];
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    Reflect.deleteProperty(navigator, "serviceWorker");
  });

  it("turns them on with a test notice, and off", async () => {
    const { subscribed } = browser();
    open();
    await userEvent.click(await bell());
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    await userEvent.click(await screen.findByRole("button", { name: "Desactivar" }));
    expect(told[0]).toEqual({ endpoint: ENDPOINT, contact: window.location.origin, enabled: true, test: true });
    expect(await screen.findByRole("button", { name: "Activar" })).toBeEnabled();
    expect(told.at(-1)).toMatchObject({ endpoint: ENDPOINT, enabled: false });
    expect(subscribed()).toBe(false);
  });

  it("keeps nothing on when the service refuses the device", async () => {
    const { subscribed } = browser();
    open();
    server.use(http.post("/api/chat/devices", () => HttpResponse.json({ detail: "No los acepta." }, { status: 422 })));
    await userEvent.click(await bell());
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No los acepta.");
    expect(subscribed()).toBe(false);
    expect(screen.getByRole("button", { name: "Activar" })).toBeEnabled();
  });

  it("explains what to do when the person says no", async () => {
    const { subscribe } = browser({ answer: "denied" });
    open();
    await userEvent.click(await bell());
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    expect(await screen.findByText(/están bloqueados/)).toBeVisible();
    expect(subscribe).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Activar" })).toBeNull();
  });

  it("tells the server again of a device that is on, without another test notice", async () => {
    const { subscribeNow } = browser({ permission: "granted" });
    await subscribeNow({ applicationServerKey: KEY });
    open();
    await bell("Avisos activados");
    expect(told).toEqual([{ endpoint: ENDPOINT, contact: window.location.origin, enabled: true }]);
  });

  it("asks to turn them on again if the server has another key", async () => {
    const { subscribeNow } = browser({ permission: "granted" });
    await subscribeNow({ applicationServerKey: "AAAA" });
    open();
    await userEvent.click(await bell());
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    await bell("Avisos activados");
    expect(told[0]).toMatchObject({ test: true });
  });

  it("asks to reload when the version that is open cannot show them", async () => {
    browser({ waiting: true });
    open();
    await userEvent.click(await bell());
    expect(screen.getByText(/versión nueva/)).toBeVisible();
  });

  it("does not lose them, nor the way to turn them off, while a new version waits", async () => {
    const { subscribeNow } = browser({ permission: "granted", waiting: true });
    await subscribeNow({ applicationServerKey: KEY });
    open();
    await userEvent.click(await bell("Avisos activados"));
    expect(screen.getByRole("button", { name: "Desactivar" })).toBeEnabled();
  });

  it("asks for the permission right after the tap, before anything else", async () => {
    const { Notification, subscribe } = browser();
    open();
    await userEvent.click(await bell());
    screen.getByRole("button", { name: "Activar" }).click();
    expect(Notification.requestPermission).toHaveBeenCalled();
    expect(subscribe).not.toHaveBeenCalled();
  });

  it("explains a failure of the browser, and replaces what it had", async () => {
    const { subscribe, subscribeNow } = browser({ permission: "granted" });
    await subscribeNow({ applicationServerKey: "AAAA" });
    subscribe.mockRejectedValueOnce(new DOMException("push service error", "AbortError"));
    open();
    await userEvent.click(await bell());
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Comprueba la conexión");
    expect(told).toEqual([]);
  });

  it.each([
    ["Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)", /pantalla de inicio/, false],
    ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", /pantalla de inicio/, false],
    ["Mozilla/5.0 (iPhone; CPU iPhone OS 16_1 like Mac OS X)", /iOS 16\.4/, true],
    ["Mozilla/5.0 (X11; Linux x86_64)", /no puede recibir/, false],
  ])("says what is missing in a browser without them: %s", async (agent, text, standalone) => {
    vi.stubGlobal("navigator", { userAgent: agent, maxTouchPoints: agent.includes("X11") ? 0 : 5, standalone });
    open();
    await userEvent.click(await bell());
    expect(screen.getByText(text)).toBeVisible();
  });

  it.each([{ push_key: null }, {}])("offers nothing if the server cannot send them: %j", async (meta) => {
    browser();
    open(meta);
    await act(() => new Promise((resolve) => setTimeout(resolve, 100)));
    expect(screen.queryByRole("button")).toBeNull();
  });
});

type Handler = (event: object) => void;

/** The real file of the service worker, with a browser made for it. */
function worker(answer: () => Promise<unknown>, windows: object[] = []) {
  const handlers = new Map<string, Handler>();
  const shown: [string, { tag: string; renotify: boolean; body: string; data: { path: string } }][] = [];
  const openWindow = vi.fn();
  const self = {
    registration: {
      pushManager: { getSubscription: () => Promise.resolve({ endpoint: ENDPOINT }) },
      showNotification: (...args: (typeof shown)[number]) => Promise.resolve(shown.push(args)),
    },
    clients: { matchAll: () => Promise.resolve(windows), openWindow },
    addEventListener: (type: string, handler: Handler) => handlers.set(type, handler),
  };
  const ask = vi.fn(() => answer().then((body) => ({ json: () => Promise.resolve(body) })));
  new Function("self", "fetch", workerCode)(self, ask);
  const send = async (type: string, event: object = {}) => {
    let work: Promise<unknown> = Promise.resolve();
    handlers.get(type)?.({ ...event, waitUntil: (promise: Promise<unknown>) => (work = promise) });
    await work;
  };
  const tap = (path: string) => send("notificationclick", { notification: { close: () => undefined, data: { path } } });
  return { shown, send, tap, openWindow, ask };
}

describe("the service worker", () => {
  it("shows what kband says, each thread in its place", async () => {
    const { shown, send, ask } = worker(() =>
      Promise.resolve([
        { title: "Uno", body: "Ha respondido.", thread_id: "a1", again: false },
        { title: "Dos", body: "Ha respondido.", thread_id: "b2", again: true },
      ]),
    );
    await send("push");
    expect(ask).toHaveBeenCalledWith("/api/chat/notices", expect.objectContaining({ body: JSON.stringify({ endpoint: ENDPOINT }) }));
    expect(shown.map(([title, { tag, renotify, data }]) => [title, tag, renotify, data.path])).toEqual([
      ["Uno", "a1", true, "/chat/a1"],
      ["Dos", "b2", false, "/chat/b2"],
    ]);
  });

  it.each([
    ["without connection", () => Promise.reject(new Error("offline"))],
    ["with nothing to tell", () => Promise.resolve([])],
    ["without a session", () => Promise.resolve({ detail: "No autorizado." })],
  ])("always shows something, also %s", async (_, answer) => {
    const { shown, send } = worker(answer);
    await send("push");
    expect(shown).toHaveLength(1);
    expect(shown[0][1].data.path).toBe("/chat");
  });

  it("does not wait for kband until the phone loses its patience", async () => {
    const { send, ask } = worker(() => Promise.resolve([]));
    const limit = vi.spyOn(AbortSignal, "timeout");
    await send("push");
    expect(limit.mock.calls[0][0]).toBeLessThanOrEqual(3000);
    expect(ask).toHaveBeenCalledWith("/api/chat/notices", expect.objectContaining({ signal: limit.mock.results[0].value }));
    limit.mockRestore();
  });

  it("opens the thread in the window that has it, in another one, or in a new one", async () => {
    const page = (path: string, navigate = vi.fn(() => Promise.resolve())) => {
      const client = { url: `https://kband.example${path}`, navigate, focus: vi.fn(() => Promise.resolve(client)) };
      return client;
    };
    const [there, other, task] = [page("/chat/a1"), page("/chat/nuevo"), page("/tasks")];
    let sw = worker(() => Promise.resolve([]), [task, other, there]);
    await sw.tap("/chat/a1");
    expect(there.focus).toHaveBeenCalled();
    expect(there.navigate).not.toHaveBeenCalled();
    await sw.tap("/chat/b2");
    expect(other.navigate).toHaveBeenCalledWith("/chat/b2");
    expect(sw.openWindow).not.toHaveBeenCalled();
    // What is half written in another page of kband stays there.
    sw = worker(() => Promise.resolve([]), [task]);
    await sw.tap("/chat/a1");
    expect(task.navigate).not.toHaveBeenCalled();
    expect(sw.openWindow).toHaveBeenCalledWith("/chat/a1");

    sw = worker(() => Promise.resolve([]), [page("/chat", vi.fn(() => Promise.reject(new TypeError()))) ]);
    await sw.tap("/chat/a1");
    expect(sw.openWindow).toHaveBeenCalledWith("/chat/a1");
    sw = worker(() => Promise.resolve([]));
    await sw.tap("/chat/a1");
    expect(sw.openWindow).toHaveBeenCalledWith("/chat/a1");
  });
});

describe("a hidden page", () => {
  it("closes its stream, and goes on from where it was", async () => {
    const urls: string[] = [];
    const sources: { closed: boolean; emit: (type: string, data: unknown, id: string) => void }[] = [];
    vi.stubGlobal(
      "EventSource",
      class {
        closed = false;
        readyState = 1;
        listeners = new Map<string, (event: Event) => void>();
        constructor(url: string) {
          urls.push(url);
          sources.push(this);
        }
        addEventListener(type: string, listener: (event: Event) => void) {
          this.listeners.set(type, listener);
        }
        removeEventListener() {}
        close() {
          this.closed = true;
        }
        emit(type: string, data: unknown, id: string) {
          this.listeners.get(type)?.(new MessageEvent(type, { data: JSON.stringify(data), lastEventId: id }));
        }
      },
    );
    const id = "a".repeat(32);
    server.use(http.get(`/api/chat/threads/${id}`, () => HttpResponse.json({ thread: { id }, items: [], more: false, rev: 4 })));
    let confirmed = 0;
    server.use(http.post(`/api/chat/threads/${id}/seen`, () => {
      confirmed += 1;
      return new HttpResponse(null, { status: 204 });
    }));
    let visible = "hidden";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visible as DocumentVisibilityState);
    const turn = (to: string) => {
      visible = to;
      document.dispatchEvent(new Event("visibilitychange"));
    };
    const store = new ThreadStore(id);
    const stop = store.start();
    // Loaded in the background: nobody is looking yet.
    await waitFor(() => expect(store.getState().phase).toBe("ready"));
    expect(urls).toEqual([]);
    turn("visible");
    expect(urls.at(-1)).toMatch(/since=4$/);
    sources[0].emit("thread", { id, status: "running" }, "8");
    await act(() => new Promise((resolve) => setTimeout(resolve, 300)));
    expect(confirmed).toBe(0);
    sources[0].emit("thread", { id, status: "idle" }, "9");
    await waitFor(() => expect(confirmed).toBe(1));
    // What arrives as the page is being hidden was seen by nobody.
    sources[0].emit("thread", { id, status: "idle" }, "9");
    turn("hidden");
    await act(() => new Promise((resolve) => setTimeout(resolve, 300)));
    expect(confirmed).toBe(1);
    expect(sources[0].closed).toBe(true);
    turn("visible");
    expect(urls.at(-1)).toMatch(/since=9$/);
    expect(urls).toHaveLength(2);
    turn("visible");
    expect(urls).toHaveLength(3);
    stop();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
});
