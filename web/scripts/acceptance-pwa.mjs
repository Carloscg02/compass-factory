// Evaluate an already-built, disposable dist directory without starting the worker.
import { chromium } from "@playwright/test";
import { preview } from "vite";

const server = await preview({
  root: process.cwd(),
  configFile: false,
  envFile: false,
  logLevel: "silent",
  build: { outDir: "." },
  preview: { host: "127.0.0.1", port: 0 },
});

let browser;
try {
  const origin = "http://127.0.0.1:" + server.httpServer.address().port;
  browser = await chromium.launch();
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
    serviceWorkers: "block",
  });
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname.startsWith("/api/")) return route.fulfill({ status: 401 });
    return route.continue();
  });
  const response = await page.goto(origin + "/login");
  const ready = await page.getByRole("button", { name: "Entrar" })
    .waitFor({ state: "visible", timeout: 3000 }).then(() => true, () => false);
  const input = page.getByLabel("Token de acceso");
  console.log(response.status(), ready && await input.isEditable() ? "login-ready" : "unavailable");
} catch (error) {
  console.error(error.message);
  process.exitCode = 125;
} finally {
  await browser?.close();
  await server.close();
}
