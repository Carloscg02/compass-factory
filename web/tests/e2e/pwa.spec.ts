import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

interface WebManifest {
  name?: string;
  short_name?: string;
  description?: string;
  lang?: string;
  display?: string;
  start_url?: string;
  scope?: string;
  background_color?: string;
  theme_color?: string;
  icons?: Array<{ src: string; sizes?: string; type?: string; purpose?: string }>;
}

test.describe("PWA manifest, icons & service worker", () => {
  test("serves valid kband manifest, PNG icons, active SW, and never caches /api/*", async ({
    page,
  }) => {
    const manifestRes = await page.request.get("/manifest.webmanifest");
    expect(manifestRes.status()).toBe(200);
    const manifest = (await manifestRes.json()) as WebManifest;

    expect(manifest.name).toBe("kband");
    expect(manifest.short_name).toBe("kband");
    expect(manifest.display).toBe("standalone");
    expect(manifest.start_url).toBe("/");
    expect(manifest.scope).toBe("/");
    expect(manifest.background_color?.toLowerCase()).toBe("#ffffff");
    expect(manifest.theme_color?.toLowerCase()).toBe("#ffffff");
    expect(manifest.lang).toBe("es");

    const icons = manifest.icons ?? [];
    expect(icons.length).toBeGreaterThanOrEqual(4);
    expect(icons).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ src: "/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" }),
        expect.objectContaining({ src: "/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" }),
        expect.objectContaining({ src: "/icon-192-maskable.png", sizes: "192x192", type: "image/png", purpose: "maskable" }),
        expect.objectContaining({ src: "/icon-512-maskable.png", sizes: "512x512", type: "image/png", purpose: "maskable" }),
      ]),
    );

    const iconUrls = [...icons.map((icon) => icon.src), "/apple-touch-icon.png"];
    for (const iconUrl of iconUrls) {
      const iconRes = await page.request.get(iconUrl);
      expect(iconRes.status(), `Failed to fetch ${iconUrl}`).toBe(200);
      expect(iconRes.headers()["content-type"]).toContain("image/png");
    }

    await mockApi(page);
    const guard = attachConsoleGuard(page);
    await page.goto("/");

    await expect(page.getByRole("heading", { level: 1, name: "Atención" })).toBeVisible();
    await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveAttribute(
      "href",
      "/apple-touch-icon.png",
    );

    const swState = await page.evaluate(async () => {
      if (!("serviceWorker" in navigator)) {
        return { supported: false, activeScript: null as string | null, cachedApiKeys: [] as string[] };
      }
      const reg = await navigator.serviceWorker.ready;
      const cacheNames = await caches.keys();
      const cachedApiKeys: string[] = [];
      for (const name of cacheNames) {
        const cache = await caches.open(name);
        const requests = await cache.keys();
        for (const req of requests) {
          const url = new URL(req.url);
          if (url.pathname.startsWith("/api/")) {
            cachedApiKeys.push(req.url);
          }
        }
      }
      return {
        supported: true,
        activeScript: reg.active?.scriptURL ?? null,
        cachedApiKeys,
      };
    });

    expect(swState.supported).toBe(true);
    expect(swState.activeScript).toContain("/sw.js");
    expect(swState.cachedApiKeys).toEqual([]);

    await expectHealthyView(page, "pwa-home", guard);
  });
});
