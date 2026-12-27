import http from "node:http";
import type { AddressInfo } from "node:net";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, test } from "./helpers/chatStack";

/** kband as it is; `again` as if the same version were installed anew, `deliver` another one. */
async function deliveries(url: string) {
  let version = 1;
  let installs = 0;
  let kept = false;
  const server = http.createServer((request, response) => {
    const old = (text: string) => text.replaceAll(`-v${version}.js`, ".js");
    const headers: http.OutgoingHttpHeaders = { ...request.headers, host: new URL(url).host };
    delete headers["accept-encoding"];
    delete headers["if-none-match"];
    const asked = http.request(url + old(request.url!), { method: request.method, headers }, (found) => {
      const page = (found.headers["content-type"] ?? "").includes("text/html");
      if (request.url !== "/sw.js" && !page) {
        response.writeHead(found.statusCode ?? 502, found.headers);
        response.flushHeaders();
        return void found.pipe(response);
      }
      const parts: Buffer[] = [];
      found.on("data", (part: Buffer) => parts.push(part));
      found.on("end", () => {
        let text = Buffer.concat(parts).toString();
        if (version > 1 && (page || !kept)) text = text.replace(/(assets\/index-[\w-]+)\.js/g, `$1-v${version}.js`);
        // The page is kept by its revision.
        text = text.replace(/(index\.html",revision:")/, `$1${version}`);
        const sent = { ...found.headers };
        delete sent["content-length"];
        response.writeHead(found.statusCode ?? 502, sent);
        response.end(page ? text : `${text}\n// ${installs}`);
      });
    });
    asked.on("error", () => response.destroy());
    response.on("close", () => asked.destroy());
    request.pipe(asked);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  return {
    url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    again: () => (installs += 1),
    deliver: () => (version += 1),
    /** Something in between, as Cloudflare, goes on giving the `sw.js` of the first version. */
    keep: (on: boolean) => (kept = on),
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
    // The same version, installed again: as an iPhone does each time it is opened.
    let loads = 0;
    page.on("load", () => (loads += 1));
    for (let times = 0; times < 3; times += 1) {
      kband.again();
      await back();
      await page.waitForTimeout(1500);
      await expect(button).toHaveCount(0);
    }
    expect(loads).toBe(0);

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
    expect(await page.locator('script[src*="-v2.js"]').count()).toBe(1);
    kband.again();
    await back();
    await page.waitForTimeout(3000);
    await expect(button).toHaveCount(0);
  } finally {
    kband.close();
  }
});

test("an old sw.js kept on the way does not ask to load again for ever", async ({ page, stack }) => {
  const kband = await deliveries(stack.url);
  try {
    kband.keep(true);
    kband.deliver();
    await page.goto(`${kband.url}/chat/nuevo`);
    await page.evaluate(() => navigator.serviceWorker.ready);
    const back = () => page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    const button = page.getByRole("button", { name: "Recargar" });
    for (let times = 0; times < 2; times += 1) {
      await page.reload();
      await expect(page.getByRole("combobox", { name: "Repetir" })).toBeVisible();
      await back();
      await page.waitForTimeout(2000);
      await expect(button).toHaveCount(0);
    }
    // Once it is gone, the next version is offered as always.
    kband.keep(false);
    kband.deliver();
    await back();
    await expect(button).toBeVisible();
    await Promise.all([page.waitForEvent("load"), button.click()]);
    await expect(page.locator('script[src*="-v3.js"]')).toHaveCount(1);
    await back();
    await page.waitForTimeout(2000);
    await expect(button).toHaveCount(0);
  } finally {
    kband.close();
  }
});
