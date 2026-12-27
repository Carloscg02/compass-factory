import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import type { BacklogItem } from "../../../src/api/types";
import { test as base, expect, type Page } from "@playwright/test";

const ROOT = path.resolve(process.cwd(), "..");
const BIN = path.join(ROOT, ".venv", "bin");
const TOKEN = "chat-token-de-prueba-0123456789abcdef";

const canListen = (port: number) =>
  new Promise<boolean>((resolve) => {
    const probe = net.createServer().once("error", () => resolve(false));
    probe.listen(port, "127.0.0.1", () => probe.close(() => resolve(true)));
  });

let nextPort = 0;

/**
 * A port from a range of this worker, below those the system hands out by itself: otherwise the
 * servers of another worker could take it before ours starts.
 */
async function freePort(): Promise<number> {
  const first = 20_000 + Number(process.env.TEST_PARALLEL_INDEX ?? 0) * 100;
  for (;;) {
    const port = first + (nextPort++ % 100);
    if (await canListen(port)) return port;
  }
}

async function kill(child: ChildProcess | undefined): Promise<void> {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  await new Promise((resolve) => {
    child.once("exit", resolve);
    child.kill("SIGKILL");
  });
}

/** kband and the chat service, both real, with a scripted agent and a network that can be cut. */
export class ChatStack {
  private readonly data = fs.mkdtempSync(path.join(os.tmpdir(), "kband-chat-"));
  private readonly sockets = new Set<net.Socket>();
  private chatPort = 0;
  private kbandPort = 0;
  private chat?: ChildProcess;
  private kband?: ChildProcess;
  private proxy?: net.Server;
  private down = false;
  url = "";

  /** The calls of the month for an agent that costs money; -1, no limit. With 0 it is not there. */
  private readonly paid: number;

  /** The repository has something in it, and a pretended GitHub. */
  private readonly published: boolean;

  constructor(paid = 0, published = false) {
    this.paid = paid;
    this.published = published;
  }

  async start(): Promise<void> {
    fs.mkdirSync(path.join(this.data, "repo"));
    if (this.published) this.publish();
    // The same name on both sides: it is how kband and the chat agree on a repository.
    const budget = this.paid > 0 && `budget:\n  max_order_calls: 6\n  max_month_calls: 30\n  chat_calls: ${this.paid}\n`;
    fs.writeFileSync(path.join(this.data, "factory.yaml"), `web:\n  repos:\n    demo: ${this.data}/repo\n${budget || ""}`);
    [this.chatPort, this.kbandPort] = [await freePort(), await freePort()];
    await Promise.all([this.startChat(), this.startKband()]);
    this.proxy = net.createServer((client) => {
      if (this.down) return client.destroy();
      const server = net.connect(this.kbandPort, "127.0.0.1");
      for (const [from, to] of [[client, server], [server, client]]) {
        this.sockets.add(from);
        from.pipe(to);
        from.on("error", () => to.destroy());
        from.on("close", () => {
          this.sockets.delete(from);
          to.destroy();
        });
      }
    });
    await new Promise<void>((resolve) => this.proxy?.listen(0, "127.0.0.1", resolve));
    this.url = `http://127.0.0.1:${(this.proxy.address() as net.AddressInfo).port}`;
  }

  private git(folder: string, ...args: string[]): string {
    const who = ["-c", "user.name=t", "-c", "user.email=t@example.com"];
    return execFileSync("git", ["-C", path.join(this.data, folder), ...who, ...args], { encoding: "utf8" }).trim();
  }

  private publish(): void {
    this.git("", "init", "-q", "--bare", "-b", "master", "origin.git");
    this.git("repo", "init", "-q", "-b", "master");
    fs.writeFileSync(path.join(this.data, "repo", "README.md"), "# Demo\n");
    this.git("repo", "add", ".");
    this.git("repo", "commit", "-q", "-m", "Primero");
    this.git("repo", "remote", "add", "origin", path.join(this.data, "origin.git"));
    this.git("repo", "push", "-q", "origin", "master");
    fs.mkdirSync(path.join(this.data, "gh"));
    fs.copyFileSync(path.join(ROOT, "tests", "support", "fake_gh.py"), path.join(this.data, "gh", "gh"));
    fs.chmodSync(path.join(this.data, "gh", "gh"), 0o755);
  }

  /** What has changed in the repository of kband itself. */
  repoStatus = () => this.git("repo", "status", "--porcelain") + this.git("repo", "branch", "--list", "factory/*");

  /** The commits of the branch that was proposed. */
  proposed = () => this.git("origin.git", "log", "--format=%s", "--branches=factory/*").split("\n");

  private async run(command: string, args: string[], port: number): Promise<ChildProcess> {
    const child = spawn(command, args, {
      cwd: this.data,
      stdio: "ignore",
      env: {
        ...process.env,
        ...(this.published && {
          FAKE_GH: path.join(this.data, "gh"),
          PATH: `${path.join(this.data, "gh")}:${process.env.PATH}`,
        }),
        COMPASS_CHAT_TOKEN: TOKEN,
        CHAT_PAID: this.paid ? "1" : "",
        COMPASS_CHAT_URL: `http://127.0.0.1:${this.chatPort}`,
      },
    });
    await expect
      .poll(() => fetch(`http://127.0.0.1:${port}/api/health`).then((r) => r.ok, () => false), { timeout: 20_000 })
      .toBe(true);
    return child;
  }

  async startChat(): Promise<void> {
    const script = path.join(ROOT, "tests", "support", "chat_stack.py");
    this.chat = await this.run(path.join(BIN, "python"), [script, String(this.chatPort), this.data], this.chatPort);
  }

  async startKband(): Promise<void> {
    const args = ["serve", "--insecure-dev", "--host", "127.0.0.1", "--port", String(this.kbandPort)];
    args.push("--repo", path.join(this.data, "repo"), "--db", path.join(this.data, "factory.db"));
    args.push("--static-dir", path.resolve("dist"), "--global-config", path.join(this.data, "factory.yaml"));
    this.kband = await this.run(path.join(BIN, "factory"), args, this.kbandPort);
  }

  /** Like the machine losing power: no chance to tidy up. */
  killChat = () => kill(this.chat);
  killKband = () => kill(this.kband);

  cut(): void {
    this.down = true;
    this.sockets.forEach((socket) => socket.destroy());
  }

  restore(): void {
    this.down = false;
  }

  /** What the chat service holds, whatever happens to kband or to the network. */
  async items(id: string): Promise<{ status: string; items: { kind: string; body: string }[] }> {
    const response = await fetch(`http://127.0.0.1:${this.chatPort}/api/threads/${id}`, {
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
    const page = (await response.json()) as { thread: { status: string }; items: { kind: string; body: string }[] };
    return { status: page.thread.status, items: page.items };
  }

  /** Straight to the service: a deletion made elsewhere while this page has no connection. */
  async remove(id: string): Promise<void> {
    await fetch(`http://127.0.0.1:${this.chatPort}/api/threads/${id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
  }

  /** As if the time of what repeats had come while everything was off. */
  async sleepUntilDue(id: string): Promise<void> {
    await Promise.all([this.killKband(), this.killChat()]);
    const sql = "UPDATE threads SET schedule=json_set(schedule,'$.next_at',1000.0) WHERE id=?";
    const code = "import sqlite3,sys; d=sqlite3.connect(sys.argv[1]); d.execute(sys.argv[2],[sys.argv[3]]); d.commit()";
    execFileSync(path.join(BIN, "python"), ["-c", code, path.join(this.data, "chat.db"), sql, id]);
    await this.startChat();
    await this.startKband();
  }

  /** Tasks in every state and some items, as if the factory had been working. */
  seedTasks(): void {
    const script = path.join(ROOT, "tests", "support", "chat_tasks.py");
    execFileSync(path.join(BIN, "python"), [script, path.join(this.data, "factory.db"), path.join(this.data, "repo")]);
  }

  /** Straight to kband, as another screen would do. */
  async backlog(method: string, itemId = "", body?: object): Promise<BacklogItem[]> {
    const response = await fetch(`http://127.0.0.1:${this.kbandPort}/api/backlog${itemId && `/${itemId}`}`, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
    const answer = (await response.json()) as { items?: BacklogItem[]; item?: BacklogItem };
    return answer.items ?? [answer.item as BacklogItem];
  }

  async finished(id: string): Promise<void> {
    await expect.poll(async () => (await this.items(id)).status, { timeout: 25_000 }).toBe("idle");
  }

  async stop(): Promise<void> {
    await Promise.all([this.killKband(), this.killChat()]);
    this.proxy?.close();
    this.sockets.forEach((socket) => socket.destroy());
    fs.rmSync(this.data, { recursive: true, force: true });
  }
}

export const test = base.extend<{ stack: ChatStack; paid: number; published: boolean }>({
  paid: [0, { option: true }],
  published: [false, { option: true }],
  stack: async ({ paid, published }, provide, testInfo) => {
    testInfo.skip(!fs.existsSync(path.join(BIN, "factory")), "needs the Python environment in .venv");
    const stack = new ChatStack(paid, published);
    await stack.start();
    await provide(stack);
    await stack.stop();
  },
});

export async function send(page: Page, text: string): Promise<void> {
  await page.getByRole("textbox", { name: "Mensaje" }).fill(text);
  await page.getByRole("button", { name: "Enviar", exact: true }).click();
}

export async function newThread(page: Page, stack: ChatStack, text: string): Promise<string> {
  await page.goto(`${stack.url}/chat/nuevo`);
  await send(page, text);
  await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
  return new URL(page.url()).pathname.split("/")[2];
}

export { expect };
