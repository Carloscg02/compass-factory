# Plan Técnico: Spec 15 (`15-control-center-pwa-ui`)

> Entrada: [`spec.md`](spec.md) · Contrato visual: [`docs/brain/design.md`](../../docs/brain/design.md) · API: Spec 14 (`src/compass_factory/adapters/web_api.py`).

---

## 1. Architecture Alignment
- La PWA es un **adaptador de presentación externo** al hexágono: solo habla HTTP con `web_api.py`. Cero lógica de negocio en el cliente (estados, transiciones y validaciones de gobernanza siguen en `core/`).
- `web/` es un proyecto Node aislado (solo en tiempo de build/desarrollo). `factory serve --static-dir web/dist` (ya existente) sirve el bundle; la VPS ARM64 no ejecuta Node.
- *Zero Personal Hardcoding*: sin dominios, repos ni tokens en `web/`; todo llega de `GET /api/meta`. Mismo origen siempre (`/api/*` relativo); en desarrollo, proxy de Vite → `127.0.0.1:8787`.
- Ajustes backend (§1.2 de la spec) respetan reglas de código vigentes: tipado estricto, TDD en seams, sin tocar contratos públicos.

## 2. ADR Gate
- **ADR 0003** cubre stack (React + Vite + TS + Tailwind v4 + `vite-plugin-pwa`), SSE sin WebSockets, servido estático y `Range 206`. Esta spec lo ejecuta sin desviaciones → **no se requiere ADR nuevo**.
- Librerías auxiliares (TanStack Query, React Router, lucide, fontsource, MSW, Vitest, Playwright) son detalles de implementación reversibles, no decisiones irreversibles.

## 3. UI / Frontend Gate
- `docs/brain/design.md` **creado y consensuado** (este turno).
- `E2E / Browser UI Tests` sigue en `N/A` en `docs/brain/architecture.md` → **Tarea T1 obligatoria: Auto-Bootstrap *Agent Eyes*** (Playwright + `ariaSnapshot` + overflow `375x812`/`1280x800` + `0` console errors) y actualización de `architecture.md`.

## 4. Stack y Estructura de `web/`

| Capa | Elección | Motivo |
|---|---|---|
| Build | Vite 6 + TypeScript `strict` | Bundle estático rápido, `vite preview` para E2E |
| UI | React 19 + React Router 7 (modo librería, `createBrowserRouter`) | Rutas anidadas para detalle/subpestañas |
| Estilos | Tailwind CSS v4 (`@tailwindcss/vite`) + `tokens.css` vía `@theme inline` | Tokens de `design.md` como única fuente |
| Datos | TanStack Query 5 | Caché, reintentos, invalidación desde SSE, estados `Loading/Error` |
| PWA | `vite-plugin-pwa` (Workbox `generateSW`) | Manifest + SW precache del shell |
| Iconos / fuentes | `lucide-react`, `@fontsource-variable/inter`, `@fontsource-variable/jetbrains-mono` | Self-hosted, offline |
| Markdown | `react-markdown` (sin `rehype-raw`) | Respuestas de Discovery/`/ask` seguras |
| Tests | Vitest + Testing Library + MSW 2 (unit/integración) · Playwright (E2E / *Agent Eyes*) | Seams públicos, sin mocks del SUT |
| Calidad | `tsc --noEmit`, ESLint (flat, `react-hooks`), script `check:tokens` | Ley 2 verificable |

```text
web/
├── index.html                    # meta iOS, theme-color doble, script anti-FOUC de tema
├── vite.config.ts                # react, tailwind, pwa, proxy /api -> 127.0.0.1:8787
├── playwright.config.ts          # webServer: vite preview; proyectos mobile 375x812 / desktop 1280x800
├── public/                       # favicon.svg, apple-touch-icon.png, icon-192/512(-maskable).png
├── scripts/check-tokens.mjs      # falla si hay #hex / px arbitrarios en src/**/*.tsx
├── src/
│   ├── main.tsx, router.tsx
│   ├── styles/tokens.css, app.css
│   ├── brand/KMark.tsx, Wordmark.tsx
│   ├── api/client.ts, types.ts, endpoints.ts     # fetch tipado + ApiError
│   ├── realtime/eventStream.ts, RealtimeProvider.tsx, useTaskStream.ts
│   ├── hooks/                     # useSession, useMeta, useTasks, useTask, useDiff, useArtifacts, useDiscovery*, useMetrics, useTheme
│   ├── ui/                        # ★ primitivas de lienzo: Section, Row, StatusDot, StatusLabel, ProgressLine,
│   │                              #   Disclosure, Segmented, OptionRows, Sheet, Button, Field, Skeleton, EmptyState, ErrorState
│   ├── shell/                     # ★ AppShell, TabBar, Rail, spaces.ts, ConnectionIndicator, ThemeToggle
│   └── features/
│       ├── auth/LoginView.tsx
│       ├── attention/             # ★ AttentionView, AttentionBlock (ADR/aprobación), LiveRunRow, TaskRow, NewTaskSheet
│       ├── task/                  # TaskDetailLayout, TaskHeader, ThreadTab, DualComposer
│       ├── diff/                  # parseUnifiedDiff.ts, DiffTab, DiffFile
│       ├── evidence/              # EvidenceTab, ImageViewer, VideoItem
│       ├── discovery/             # SessionList, SessionChat, LaunchSheet
│       └── factory/               # FactoryView, PresetPanel, MetricsTable
└── tests/
    ├── unit/ ...                  # Vitest + MSW
    └── e2e/                       # Playwright: fixtures/, ui-health.spec.ts, <vista>.spec.ts, helpers/agentEyes.ts
```

## 5. Diseño Detallado por Componente

### 5.1 Cliente API y Sesión
- `request<T>(path, init)` → `fetch('/api' + path, {credentials: 'include', headers: {'Content-Type': 'application/json'}})`; no-`2xx` lanza `ApiError(status, detail)` leyendo `detail` de FastAPI.
- `QueryClient` global con `onError`: si `ApiError.status === 401` → `queryClient.clear()` + navegación a `/login?next=…`. Reintentos solo para `>= 500`/red (máx. 2).
- `types.ts` refleja los payloads reales de Spec 14 (`TaskStatus` = `QUEUED|RUNNING|PAUSED_COOLDOWN|AWAITING_APPROVAL|COMPLETED|FAILED|CANCELLED`, `pending_decision`, `step_runs`, artefactos, sesiones). Antes de escribirlos, el Builder extrae fixtures JSON reales llamando a la API con `TestClient` (script `tests/fixtures` en Python) para no inventar campos.
- Historial `/ask` y `/feedback` del `Hilo`: `feedback` persiste en backend (aparece en `step_runs`); `/ask` es efímero → se guarda en caché de sesión por `task_id` (memoria), sin persistir.

### 5.2 Motor SSE (`realtime/`)
- `EventStream` (clase pura, `EventSource` y `setTimeout` inyectables): guarda último `lastEventId`; en `error` con `readyState === CLOSED` reabre con backoff `min(30s, 1s·2^n)` + jitter `±20 %`, pasando `?since=` (global) o `?since_event=&since_log=` (tarea) parseando el cursor `evt:N|log:M`; resetea `n` al recibir mensaje.
- `RealtimeProvider`: una conexión global a `/api/events`; mapea `stage_started`/`stage_completed`/cambios de estado → `queryClient.setQueryData`/`invalidateQueries(['tasks'])`, `['task', id]`; `discovery_turn_*` → `['discovery', sessionId]`. Expone `status: 'live'|'reconnecting'` para `ConnectionIndicator`.
- Listeners `visibilitychange` (`visible`) y `online` fuerzan reconexión inmediata + `invalidateQueries`.
- `useTaskStream(taskId, enabled)`: abre stream de tarea solo si `enabled`; buffer circular `500` líneas.

### 5.3 Shell y Navegación
- `spaces.ts` exporta el array declarativo de espacios; `TabBar` (móvil) y `Rail` (desktop) lo renderizan con el mismo componente `SpaceLink`. Breakpoint único `lg` = `1024px`.
- `TaskDetailLayout` es una ruta fuera del `AppShell` con barra superior propia (`Atrás`, título, estado) y `<Outlet/>` para subpestañas.
- Tema: `useTheme` (`system|light|dark` en `localStorage['kband.theme']`) escribe `data-theme` y actualiza `<meta name="theme-color">`; script inline en `index.html` evita FOUC.

### 5.4 Vistas
- **Atención**: 3 queries independientes (`status=AWAITING_APPROVAL`, `status=RUNNING`, recientes filtrados) para que cada sección tenga sus 4 estados. `pending_decision` se lee del detalle/serialización de tarea. `LiveRunRow` deriva `n/N` de los eventos de etapa y del workflow (`GET /api/meta`).
- **Diff**: `parseUnifiedDiff` puro (cabeceras `diff --git`, `---/+++`, `@@ -a,b +c,d @@`, `Binary files`, `\ No newline`). Render por fichero con `content-visibility: auto` para diffs grandes; bloque con `overflow-x-auto` y `min-w-0` en todos los ancestros flex/grid (causa nº 1 de overflow de página).
- **Evidencias**: URLs directas a `/api/tasks/{id}/artifacts/{path}` (cookie same-origin; `<video>` usa `Range` nativo). `ImageViewer` en `Sheet` a pantalla completa.
- **Compositor dual**: `position: sticky; bottom: 0` + `padding-bottom: env(safe-area-inset-bottom)`; `Segmented` `Preguntar | Pedir cambios`; `target_stage` desde las etapas del workflow de la tarea.
- **Discovery**: `SessionList` + `SessionChat` (lado a lado en `>= 1024px`, apilados en móvil); `LaunchSheet` reutiliza `Field`/`OptionRows`/`Segmented`.
- **Fábrica**: `PresetPanel` (selector de preset + tabla de roles con override) y `MetricsTable` (`<table>` semántica, `.num` a la derecha).

### 5.5 PWA e Iconos
- Iconos derivados del SVG maestro `KMark` (export a PNG en build con script `scripts/gen-icons.mjs` usando `sharp`, o PNG generados una vez y versionados en `public/`; se prefiere lo segundo para no añadir `sharp` al pipeline).
- `vite-plugin-pwa`: `manifest` de `CA-2`, `workbox.navigateFallback: '/index.html'`, `navigateFallbackDenylist: [/^\/api\//]`, sin `runtimeCaching` para `/api`.

### 5.6 Ajustes Backend
- **`serve_spa`**: eliminar el catch-all `@app.get("/{full_path:path}")` y sustituirlo por: (a) `app.mount("/assets", StaticFiles(directory=static/"assets"))` para el bundle con hash; (b) un `exception_handler(404)` (`StarletteHTTPException`) que, si la ruta **no** empieza por `/api` y el método es `GET`/`HEAD`, sirve el fichero estático de primer nivel si existe (`favicon.svg`, `manifest.webmanifest`, `sw.js`…, con la validación anti-traversal actual) o `index.html`; en otro caso devuelve el JSON `404` estándar. Así `/api/*` conserva `404`/`405` nativos de Starlette.
- **`_PathLockRegistry`**: entradas `{path: (lock, refcount)}`; nuevo `@contextmanager hold(path)` que incrementa refcount bajo `_guard`, adquiere el lock fuera del guard, y en `finally` libera y decrementa; poda solo `refcount == 0`. Adaptar el único llamador (`discovery.py:298`). `for_path` se mantiene como alias deprecado solo si algún test lo usa.

## 6. Seams bajo Prueba y Verificación
| Seam | Herramienta | Qué se prueba |
|---|---|---|
| `serve_spa` / handler 404 | `pytest` + `TestClient` | `CA-13` (`404`/`405` JSON en `/api/*`, fallback SPA, estáticos, traversal) |
| `_PathLockRegistry` | `pytest` + `threading` real | Un mutex por ruta con esperadores; poda solo refcount `0` |
| `client.ts`, hooks | Vitest + MSW | `401` → logout, `ApiError`, filtros, mutaciones |
| `parseUnifiedDiff` | Vitest | Fixtures reales (`diff.patch` de Spec 13): multi-fichero, binario, renombrado, sin newline |
| `EventStream` | Vitest + fake `EventSource` + fake timers | Backoff, cursor `since*`, `visibilitychange`/`online` |
| Vistas | Playwright + `page.route` | Flujos de `CA-1..CA-12` y verificación en 3 puntos |

### Regla de Verificación Visual en 3 Puntos (por cada tarea de UI)
Helper `tests/e2e/helpers/agentEyes.ts` → `expectHealthyView(page, name)`:
1. `await page.locator('body').ariaSnapshot()` → assert de headings (`h1` único por vista → `h2` por sección), roles (`navigation`, `tablist`, `button` con nombre accesible) y guardado en `test-results/aria/<vista>-<viewport>.yml` (adjuntado a la **Prueba Observada**).
2. En proyectos `mobile` (`375x812`, `isMobile`, `hasTouch`) y `desktop` (`1280x800`): `document.documentElement.scrollWidth <= document.documentElement.clientWidth`.
3. `0` eventos `pageerror` y `0` `console.error` durante render e interacción.
Más: cada vista se verifica en los 4 estados mediante fixtures (`loading` con `route` retardado, `empty`, `error 500`, `populated`) y en tema claro y oscuro.

### Comandos (a registrar en `docs/brain/architecture.md` en T1)
- E2E / Browser UI Tests: `npm --prefix web run test:e2e` (Playwright, Chromium; WebKit opcional para Safari).
- Frontend unit: `npm --prefix web run test` · Static: `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens`.
- Backend: `pytest` · `ruff check` (sin cambios).

## 7. Riesgos y Mitigaciones
| Riesgo | Mitigación |
|---|---|
| iOS Safari: teclado tapa el compositor | `sticky` + `visualViewport` resize listener; verificación manual en dispositivo antes de cerrar |
| `EventSource` no reconecta tras suspensión iOS | `visibilitychange` fuerza reconexión + resync |
| SW sirve bundle viejo | `registerType: 'prompt'` + aviso *Recargar* |
| Diffs enormes | Colapsado `> 400` líneas + `content-visibility` |
| Deriva estética del Builder | Primitivas ★ hechas por Main antes de delegar; `check:tokens`; Auditor revisa Anti-Carditis |
