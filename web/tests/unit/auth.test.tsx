import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { LoginView } from "@/features/auth/LoginView";
import { buildLoginPath, sanitizeNextPath } from "@/features/auth/redirect";
import { RequireAuth } from "@/features/auth/RequireAuth";
import { useLogoutMutation } from "@/hooks/useSession";
import { server } from "./msw/server";

function LogoutButton() {
  const logoutMutation = useLogoutMutation();
  return (
    <button type="button" onClick={() => logoutMutation.mutate()}>
      Cerrar sesión
    </button>
  );
}

function renderAuthApp(initialEntries: string[]) {
  const onUnauthorized = vi.fn();
  const queryClient = createAppQueryClient({ onUnauthorized });
  queryClient.setDefaultOptions({
    queries: {
      retry: (count, err) => !(err instanceof Error && "status" in err && (err as { status: number }).status < 500) && count < 2,
      retryDelay: 0,
    },
  });

  const router = createMemoryRouter(
    [
      { path: "/login", element: <LoginView /> },
      {
        element: <RequireAuth />,
        children: [
          {
            path: "/",
            element: (
              <div>
                <h1>Atención</h1>
                <LogoutButton />
              </div>
            ),
          },
          {
            path: "/discovery/:id",
            element: <h1>Discovery Detail</h1>,
          },
        ],
      },
    ],
    { initialEntries },
  );

  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  return { queryClient, router, onUnauthorized };
}

describe("sanitizeNextPath & buildLoginPath", () => {
  it("keeps safe relative paths with query strings and rejects open redirects", () => {
    expect(sanitizeNextPath("/discovery/1?x=2")).toBe("/discovery/1?x=2");
    expect(sanitizeNextPath("/")).toBe("/");
    expect(sanitizeNextPath("//evil.com")).toBe("/");
    expect(sanitizeNextPath("https://evil.com")).toBe("/");
    expect(sanitizeNextPath("/\\evil.com")).toBe("/");
    expect(sanitizeNextPath("/login")).toBe("/");
    expect(sanitizeNextPath(null)).toBe("/");
    expect(buildLoginPath("/discovery/1", "?x=2")).toBe("/login?next=%2Fdiscovery%2F1%3Fx%3D2");
  });
});

describe("RequireAuth & LoginView", () => {
  it("redirects unauthenticated users to /login?next=... and logs in back to target", async () => {
    let authed = false;
    server.use(
      http.get("/api/auth/me", () =>
        authed
          ? HttpResponse.json({ authenticated: true, mode: "session" })
          : HttpResponse.json({ detail: "Authentication required." }, { status: 401 }),
      ),
      http.post("/api/auth/login", async ({ request: req }) => {
        const body = (await req.json()) as { token: string };
        if (body.token === "valid-token") {
          authed = true;
          return HttpResponse.json({ authenticated: true, mode: "session" });
        }
        return HttpResponse.json({ detail: "Invalid credentials." }, { status: 401 });
      }),
      http.get("/api/events", () => new HttpResponse("", { status: 200, headers: { "content-type": "text/event-stream" } })),
    );

    const user = userEvent.setup();
    const { router } = renderAuthApp(["/discovery/1?x=2"]);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Accede a kband" })).toBeInTheDocument();
    });
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe("?next=%2Fdiscovery%2F1%3Fx%3D2");

    // Wrong token shows generic inline 401 message
    await user.type(screen.getByLabelText("Token de acceso"), "wrong");
    await user.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Token no válido.");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    // Valid token authenticates and navigates to next
    await user.clear(screen.getByLabelText("Token de acceso"));
    await user.type(screen.getByLabelText("Token de acceso"), "valid-token");
    await user.click(screen.getByRole("button", { name: "Entrar" }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Discovery Detail" })).toBeInTheDocument();
    });
    expect(router.state.location.pathname).toBe("/discovery/1");
    expect(router.state.location.search).toBe("?x=2");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("shows generic error on 500 from login and supports Retry on RequireAuth 500", async () => {
    let meCalls = 0;
    server.use(
      http.get("/api/auth/me", () => {
        meCalls += 1;
        if (meCalls <= 3) {
          return HttpResponse.json({ detail: "Database locked" }, { status: 500 });
        }
        return HttpResponse.json({ authenticated: true, mode: "session" });
      }),
      http.get("/api/events", () => new HttpResponse("", { status: 200, headers: { "content-type": "text/event-stream" } })),
    );

    const user = userEvent.setup();
    renderAuthApp(["/"]);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    const retryBtn = screen.getByRole("button", { name: "Reintentar" });
    await user.click(retryBtn);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Atención" })).toBeInTheDocument();
    });
  });

  it("shows generic server error on login 500 and clears session on logout", async () => {
    let authed = true;
    server.use(
      http.get("/api/auth/me", () =>
        authed
          ? HttpResponse.json({ authenticated: true, mode: "session" })
          : HttpResponse.json({ detail: "Authentication required." }, { status: 401 }),
      ),
      http.post("/api/auth/login", () => HttpResponse.json({ detail: "Internal error" }, { status: 500 })),
      http.post("/api/auth/logout", () => {
        authed = false;
        return HttpResponse.json({ authenticated: false });
      }),
      http.get("/api/events", () => new HttpResponse("", { status: 200, headers: { "content-type": "text/event-stream" } })),
    );

    const user = userEvent.setup();
    const { queryClient } = renderAuthApp(["/"]);

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Atención" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Cerrar sesión" }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Accede a kband" })).toBeInTheDocument();
    });
    expect(queryClient.getQueryData(["meta"])).toBeUndefined();

    await user.type(screen.getByLabelText("Token de acceso"), "any-token");
    await user.click(screen.getByRole("button", { name: "Entrar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/No se pudo iniciar sesión/);
  });
});
