import http from "node:http";
import type { AddressInfo } from "node:net";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, test } from "./helpers/chatStack";

/** kband as it is, and later as if another version had been delivered. */
async function deliveries(url: string) {
  let version = 1;
  const server = http.createServer((request, response) => {
    const headers = { ...request.headers, host: new URL(url).host };
    const asked = http.request(`${url}${request.url}`, { method: request.method, headers }, (found) => {
      const worker = request.url === "/sw.js";
      const rest = { ...found.headers };
      delete rest["content-length"];
      response.writeHead(found.statusCode ?? 502, worker ? rest : found.headers);
      found.pipe(response, { end: !worker });
      response.flushHeaders();
      if (worker) found.on("end", () => response.end(`\n// ${version}`));
    });
    asked.on("error", () => response.destroy());
    response.on("close", () => asked.destroy());
    request.pipe(asked);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  return {
    url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    deliver: () => (version += 1),
    close: () => (server.closeAllConnections(), server.close()),
  };
}

test("a new version is found on coming back to the app, and its button is over an open chat", async ({ page, stack }, info) => {
  const kband = await deliveries(stack.url);
  try {
    const guard = attachConsoleGuard(page);
    await page.goto(`${kband.url}/chat/nuevo`);
    await page.evaluate(() => navigator.serviceWorker.ready);
    await page.reload(); // From here on, it is the version that the device keeps.
    await expect(page.getByRole("combobox", { name: "Repetir" })).toBeVisible();
    const back = () => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await back();
    const button = page.getByRole("button", { name: "Recargar" });
    await expect(button).toHaveCount(0);

    // The browser looks by itself a moment after a page is loaded, and then no more.
    await page.waitForTimeout(4000);
    kband.deliver();
    await page.waitForTimeout(3000);
    await expect(button).toHaveCount(0);
    await back();
    await expect(button).toBeVisible();
    // Neither the strip nor the screen of the chat hides the other.
    const strip = (await page.getByRole("status").filter({ has: button }).boundingBox())!;
    const header = (await page.locator("header:has(h1)").boundingBox())!;
    expect(header.y).toBeGreaterThanOrEqual(strip.y + strip.height - 1);
    const send = (await page.getByRole("button", { name: "Enviar" }).boundingBox())!;
    expect(send.y + send.height).toBeLessThanOrEqual(page.viewportSize()!.height);
    await expectHealthyView(page, "pwa-update", guard);
    await page.screenshot({ path: `test-results/pwa-update-${info.project.name}.png` });

    await Promise.all([page.waitForEvent("load"), button.click()]);
    await expect(page.getByRole("combobox", { name: "Repetir" })).toBeVisible();
    await expect(button).toHaveCount(0);
  } finally {
    kband.close();
  }
});
