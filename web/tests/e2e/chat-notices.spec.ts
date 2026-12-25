import http from "node:http";
import type { AddressInfo } from "node:net";
import type { Worker } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, newThread, send, test } from "./helpers/chatStack";

interface WorkerScope {
  registration: {
    scope: string;
    pushManager: { getSubscription: () => Promise<{ endpoint: string } | null> };
    getNotifications: () => Promise<{ title: string; body: string; data: { path: string } }[]>;
  };
}

// The light browser of the other tests refuses every notice.
test.use({ channel: "chromium" });

test.describe("Notices, with the real worker and servers", () => {
  test("an answer nobody is looking at ends up as a notice of this device", async ({ page, stack, context }) => {
    // The service of the phone's maker, which no test can use.
    const calls: http.IncomingHttpHeaders[] = [];
    const service = http.createServer((request, response) => {
      calls.push(request.headers);
      response.writeHead(201).end();
    });
    await new Promise<void>((resolve) => service.listen(0, "127.0.0.1", resolve));
    const endpoint = `http://127.0.0.1:${(service.address() as AddressInfo).port}/movil`;

    await context.grantPermissions(["notifications"], { origin: stack.url });
    const started = context.waitForEvent("serviceworker");
    const id = await newThread(page, stack, "hola");
    await expect(page.getByText(/^Listo/)).toBeVisible();
    const worker: Worker = await started;
    await page.evaluate(() => navigator.serviceWorker.ready);
    await worker.evaluate((address) => {
      const { pushManager } = (globalThis as unknown as WorkerScope).registration;
      pushManager.getSubscription = () => Promise.resolve({ endpoint: address });
    }, endpoint);
    const enabled = await page.evaluate(
      (address) =>
        fetch("/api/chat/devices", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ endpoint: address, contact: "https://kband.example", enabled: true }),
        }).then((response) => response.status),
      endpoint,
    );
    expect(enabled).toBe(204);

    // Seen: no notice.
    const confirmed = page.waitForResponse((response) => response.url().endsWith("/seen") && response.status() === 204);
    await send(page, "otra");
    await expect(page.getByText(/^Listo/)).toHaveCount(2);
    await confirmed;
    await page.waitForTimeout(2500);
    expect(calls).toHaveLength(0);

    await send(page, "eco 60 20");
    await expect(page.getByRole("button", { name: "Detener" })).toBeVisible();
    await page.goto(`${stack.url}/chat`);
    await expect.poll(() => calls.length).toBe(1);

    const devtools = await context.newCDPSession(page);
    const registration = new Promise<string>((resolve) =>
      devtools.on("ServiceWorker.workerRegistrationUpdated", ({ registrations }) => {
        if (registrations[0]) resolve(registrations[0].registrationId);
      }),
    );
    await devtools.send("ServiceWorker.enable");
    await devtools.send("ServiceWorker.deliverPushMessage", {
      origin: stack.url,
      registrationId: await registration,
      data: "",
    });
    const shown = () =>
      worker.evaluate(async () => {
        const found = await (globalThis as unknown as WorkerScope).registration.getNotifications();
        return found.map(({ title, body, data }) => ({ title, body, path: data.path }));
      });
    await expect
      .poll(shown)
      .toEqual([{ title: "hola", body: "El agente ha respondido.", path: `/chat/${id}` }]);
    service.close();
  });

  for (const theme of ["light", "dark"] as const) {
    test(`the bell explains itself in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(`${stack.url}/chat`);
      await page.getByRole("button", { name: "Avisos" }).click();
      await expect(page.getByRole("dialog", { name: "Avisos en este dispositivo" })).toBeVisible();
      await expectHealthyView(page, `notices-${theme}`, guard);
      await page.screenshot({ path: `test-results/notices-${theme}-${info.project.name}.png` });
    });
  }
});
