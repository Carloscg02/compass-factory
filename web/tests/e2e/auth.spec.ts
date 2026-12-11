import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

test.describe("Auth & Login", () => {
  test("redirects unauthenticated navigation to /login?next=..., rejects wrong token, and logs in back to target", async ({
    page,
  }) => {
    let authed = false;
    const api = await mockApi(page, {
      "GET /api/auth/me": () =>
        authed
          ? { status: 200, body: { authenticated: true, mode: "session" } }
          : { status: 401, body: { detail: "Authentication required." } },
      "POST /api/auth/login": (req) => {
        const body = req.bodyJson as { token?: string } | undefined;
        if (body?.token === "secret-123") {
          authed = true;
          return { status: 200, body: { authenticated: true, mode: "session" } };
        }
        return { status: 401, body: { detail: "Invalid credentials." } };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [401] });
    await page.goto("/discovery");

    await expect(page).toHaveURL(/\/login\?next=%2Fdiscovery$/);
    await expect(page.getByRole("heading", { level: 1, name: "Accede a kband" })).toBeVisible();
    await expectHealthyView(page, "login", guard);

    // Wrong token
    await page.getByLabel("Token de acceso").fill("bad-token");
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page.getByRole("alert")).toContainText("Token no válido.");

    // Valid token
    await page.getByLabel("Token de acceso").fill("secret-123");
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page).toHaveURL(/\/discovery$/);
    await expect(page.getByRole("heading", { level: 1, name: "Discovery" })).toBeVisible();

    const loginCalls = api.requests.filter((r) => r.method === "POST" && r.pathname === "/api/auth/login");
    expect(loginCalls.map((r) => r.bodyJson)).toEqual([
      { token: "bad-token" },
      { token: "secret-123" },
    ]);
    expect(guard.errors).toEqual([]);
  });

  test("RequireAuth shows ErrorState on 500 and recovers on Reintentar", async ({ page }) => {
    let attempts = 0;
    await mockApi(page, {
      "GET /api/auth/me": () => {
        attempts += 1;
        if (attempts <= 3) {
          return { status: 500, body: { detail: "Server unavailable" } };
        }
        return { status: 200, body: { authenticated: true, mode: "session" } };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/");

    const alert = page.getByRole("alert");
    await expect(alert).toContainText("No se pudo comprobar la sesión");
    await page.getByRole("button", { name: "Reintentar" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Atención" })).toBeVisible();
    expect(guard.errors).toEqual([]);
  });

  for (const theme of ["light", "dark"] as const) {
    test(`login view is healthy in ${theme}`, async ({ page }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);
      await mockApi(page, {
        "GET /api/auth/me": { status: 401, body: { detail: "Authentication required." } },
      });

      const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [401] });
      await page.goto("/login");
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expectHealthyView(page, `login-${theme}`, guard);
    });
  }
});
