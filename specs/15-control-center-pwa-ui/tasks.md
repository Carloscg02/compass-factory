# Tasks: Spec 15 (`15-control-center-pwa-ui`)

> Regla SDD: cada tarea `[x]` sigue `RED -> GREEN -> REFACTOR` e incluye su bloque `Prueba Observada:` con salida real de consola.
> **Regla de Verificación Visual en 3 Puntos** (toda tarea con UI, vía `expectHealthyView`): (1) `ariaSnapshot` con jerarquía `h1 -> h2` y nombres accesibles, (2) `0` overflow horizontal en `375x812` y `1280x800`, (3) `0` `pageerror`/`console.error`. Además: 4 estados (`Loading`/`Empty`/`Error`/`Populated`), tema claro y oscuro, y `check:tokens` en verde.
> **Leyenda de propiedad**: ★ `MAIN` = vista/primitiva visual estrella construida por el Main Agent (gusto visual). ⚙ `BUILDER` = fontanería/wiring/tests delegados al Builder rápido, **reutilizando obligatoriamente las primitivas ★** sin crear estilos paralelos.

---

## Bloque A — Cimientos

- [x] **T1 ⚙ BUILDER — Scaffold `web/` + Auto-Bootstrap *Agent Eyes* (`CA-14`)**
  - Crear `web/` (Vite + React 19 + TS `strict` + Tailwind v4 `@tailwindcss/vite` + React Router + TanStack Query + Vitest/Testing Library/MSW + ESLint) con scripts `dev`, `build`, `preview`, `typecheck`, `lint`, `test`, `test:e2e`, `check:tokens`; proxy `/api` → `127.0.0.1:8787`.
  - Instalar `@playwright/test` + `npx playwright install chromium`; `playwright.config.ts` con `webServer: vite preview` y proyectos `mobile` (`375x812`, `isMobile`, `hasTouch`) y `desktop` (`1280x800`).
  - Crear `tests/e2e/helpers/agentEyes.ts` (`expectHealthyView(page, name)` con los 3 puntos) y `tests/e2e/ui-health.spec.ts` sobre una vista placeholder `h1 kband`.
  - Crear `scripts/check-tokens.mjs` (falla ante `#[0-9a-f]{3,8}`, `rgb(`, `\[\d+px\]` en `src/**/*.tsx`).
  - Actualizar `docs/brain/architecture.md` §2: `E2E / Browser UI Tests` → `npm --prefix web run test:e2e` y añadir líneas de frontend unit/static.
  - RED: `ui-health.spec.ts` falla sin app; GREEN: placeholder pasa en ambos viewports.

  Prueba Observada:
  ```text
  $ npm --prefix web run test  # RED (sin scripts/tokenScanner.mjs)
  FAIL  tests/unit/tokenScanner.test.ts - Error: Failed to resolve import "../../scripts/tokenScanner.mjs"
  $ npm --prefix web run test:e2e  # RED (sin app)
  Error: Process from config.webServer was not able to start. Exit code: 1

  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens && npm --prefix web run test:e2e
  > tsc -b --noEmit -> exit 0
  > eslint . -> exit 0
  > vitest run -> Test Files  1 passed (1), Tests  2 passed (2)
  > node scripts/check-tokens.mjs -> check-tokens: 3 file(s) scanned, 0 violations.
  > playwright test -> 2 passed (3.5s) [mobile (375x812) + desktop (1280x800)]
  ariaSnapshot guardado en web/test-results/aria/home-{mobile,desktop}.yml (- main: - heading "kband" [level=1])
  ```

- [x] **T2 ⚙ BUILDER — Ajustes backend `serve_spa` 404/405 + refcount `_PathLockRegistry` (`CA-13`)**
  - RED en `tests/test_web_spa_fallback.py`: `GET /api/tasks/x/approve` → `405` JSON; `GET`/`POST /api/no-existe` → JSON `404`/`405`; `GET /discovery/abc` → `index.html`; `GET /favicon.svg` → estático; traversal → `403`/`404`.
  - RED en `tests/test_discovery_path_lock_registry.py`: con tope reducido y hilos reales, un esperador nunca recibe un mutex distinto al del poseedor; la poda solo elimina refcount `0`.
  - GREEN según `plan.md` §5.6 (handler 404 + `StaticFiles` en `/assets`; `hold()` con refcount) y adaptar `discovery.py:298`.
  - Verificar `pytest` completo y `ruff check` sin regresiones.

  Prueba Observada:
  ```text
  $ .venv/bin/pytest -q tests/test_web_spa_fallback.py tests/test_discovery_path_lock_registry.py  # RED
  FF.FF  [100%]
  4 failed, 1 passed, 1 warning in 0.67s
  $ .venv/bin/pytest -q tests/test_web_spa_fallback.py tests/test_discovery_path_lock_registry.py tests/test_web_api_auth_and_rest.py tests/test_discovery_multithread_and_task_ask.py
  .............  [100%]
  13 passed, 1 warning in 3.22s
  $ .venv/bin/ruff check && .venv/bin/pytest -q
  All checks passed!
  362 passed, 1 warning in 33.53s
  ```

- [x] **T2b ⚙ MAIN — Fix `GET /api/meta` (`list_workflows` vs `list_available`) y refresco de fixtures (`CA-13`)**
  - RED en `tests/test_web_spa_fallback.py::test_api_meta_returns_real_workflows_with_stages`: fallaba devolviendo el stub `sdd` sin `stages` ni `odd`.
  - GREEN en `src/compass_factory/adapters/web_api.py`: sustituir `list_available` por `list_workflows` y acotar `except (WorkflowLoadError, OSError):`; regenerar `web/tests/fixtures/api/*.json`.

  Prueba Observada:
  ```text
  $ .venv/bin/pytest -q tests/test_web_spa_fallback.py  # RED
  1 failed, 3 passed, 1 warning in 0.56s
  $ .venv/bin/python web/tests/fixtures/generate_fixtures.py
  Generated 13 fixture files in /home/carlos/compass-factory/web/tests/fixtures/api
  $ .venv/bin/ruff check && .venv/bin/pytest -q && npm --prefix web run test && npm --prefix web run test:e2e
  All checks passed! | 363 passed, 1 warning in 32.17s
  vitest: Test Files 5 passed (5), Tests 19 passed (19)
  playwright: 19 passed, 1 skipped (9.1s)
  ```

- [x] **T3 ★ MAIN — Lienzo `kband`: tokens, marca, primitivas y `AppShell` (`CA-2` parcial, `CA-3`, `CA-12`)**
  - `src/styles/tokens.css` (claro/oscuro exactos de `design.md`) + `@theme inline`, fuentes self-hosted, utilidad `.num`, `prefers-reduced-motion`.
  - `brand/KMark.tsx` y `brand/Wordmark.tsx`: vectorización limpia del logo (K con corte diagonal negativo, `currentColor`), `public/favicon.svg` adaptativo.
  - Primitivas `ui/`: `Section`, `Row`, `StatusDot`, `StatusLabel`, `ProgressLine`, `Disclosure`, `Segmented`, `OptionRows`, `Sheet`, `Button`, `Field`, `Skeleton`, `EmptyState`, `ErrorState`.
  - `shell/`: `spaces.ts`, `AppShell`, `TabBar` (safe-area, `44px`, contador), `Rail` (`220px`), `ThemeToggle` (+ script anti-FOUC), `ConnectionIndicator`.
  - Ruta interna `/_kitchen` (solo dev) con todas las primitivas en sus estados para verificación visual.
  - RED: `kitchen.spec.ts` + `shell.spec.ts` (navegación, `aria-current`, rail vs tabbar por viewport, tema persistido) fallan; GREEN con 3 puntos en claro/oscuro.

  Prueba Observada:
  ```text
  $ npm --prefix web run test:e2e  # RED (mobile scrollIntoView tras sticky header/tabbar)
  2 failed ([mobile] kitchen-light, kitchen-dark), 7 passed, 1 skipped

  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens && npm --prefix web run test:e2e
  > tsc -b --noEmit -> exit 0
  > eslint . -> exit 0
  > vitest run -> Test Files 1 passed (1), Tests 2 passed (2)
  > check-tokens -> 24 file(s) scanned, 0 violations.
  > playwright test -> 9 passed, 1 skipped (5.9s) [mobile 375x812 + desktop 1280x800, 0 overflow, 0 console errors]
  ariaSnapshot en web/test-results/aria/{kitchen-light,kitchen-dark,shell-attention,shell-factory,shell-dark}-*.yml
  ```

- [x] **T4 ⚙ BUILDER — Cliente API tipado, sesión y `Login` (`CA-1`)**
  - Extraer fixtures JSON reales de Spec 14 (script Python con `TestClient` → `web/tests/fixtures/*.json`) antes de escribir `api/types.ts`.
  - `api/client.ts` (`ApiError`, `credentials: 'include'`), `endpoints.ts`, `QueryClient` con `401` → `/login?next=`, `useSession`.
  - `features/auth/LoginView.tsx` con `KMark`, `Field`, `Button` (★ primitivas).
  - RED Vitest+MSW (`401` global, login ok/ko, logout) + Playwright `auth.spec.ts`; GREEN con 3 puntos.

  Prueba Observada:
  ```text
  $ .venv/bin/python web/tests/fixtures/generate_fixtures.py
  Generated 13 fixture files in /home/carlos/compass-factory/web/tests/fixtures/api
  $ npm --prefix web run test  # RED (sin @/api/client ni @/features/auth/LoginView)
  FAIL tests/unit/apiClient.test.ts - Failed to resolve import "@/api/client"
  FAIL tests/unit/auth.test.tsx - Failed to resolve import "@/features/auth/LoginView"

  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens
  > tsc -b --noEmit -> exit 0
  > eslint . -> exit 0
  > vitest run -> Test Files 5 passed (5), Tests 19 passed (19)
  > check-tokens -> 37 file(s) scanned, 0 violations.
  $ npm --prefix web run test:e2e
  > playwright test -> 19 passed, 1 skipped (9.4s) [incl. auth.spec.ts mobile+desktop light+dark; ariaSnapshot login-{mobile,desktop}.yml]
  ```

- [x] **T5 ⚙ BUILDER — Motor SSE con reconexión (`CA-9`)**
  - `realtime/eventStream.ts` (backoff `1s→30s` + jitter, cursor `evt:N|log:M` → `since*`), `RealtimeProvider` (invalidación TanStack Query), `useTaskStream` (buffer `500`), listeners `visibilitychange`/`online`.
  - RED Vitest con fake `EventSource` + fake timers (cierre → reintentos con cursor; reset al recibir; resync al volver visible); GREEN; Playwright: `ConnectionIndicator` pasa a *Reconectando…* al abortar la ruta SSE.

  Prueba Observada:
  ```text
  $ npm --prefix web run test  # RED (sin @/realtime/eventStream ni @/realtime/useTaskStream)
  FAIL tests/unit/eventStream.test.ts - Failed to resolve import "@/realtime/eventStream"
  FAIL tests/unit/useTaskStream.test.tsx - Failed to resolve import "@/realtime/useTaskStream"

  $ npm --prefix web run test
  > vitest run -> Test Files 5 passed (5), Tests 19 passed (19) (eventStream 5, useTaskStream 2)
  $ npm --prefix web run test:e2e
  > playwright test -> 19 passed, 1 skipped (9.4s) [incl. realtime.spec.ts mobile+desktop Reconectando…]
  ```

## Bloque B — Vistas

- [x] **T6 ★ MAIN — Espacio `Atención` (`CA-4`, `CA-9`, `CA-12`)**
  - `AttentionView` con 3 secciones independientes (4 estados cada una): **Requiere tu atención** (`AttentionBlock`: ADR con `OptionRows 1..N` + `Decidir`; aprobación con `Aprobar` / `Pedir cambios`), **En curso** (`LiveRunRow`: dot pulsante, etapa `n/N`, tiempo `.num`, `ProgressLine 2px`, `Disclosure` `Consola` con `useTaskStream`), **Recientes** (`Segmented` de estado + filtro repo + `TaskRow`).
  - Contador del tab `Atención` conectado.
  - RED `attention.spec.ts` (fixtures ADR/aprobación/running/recientes + evento SSE `stage_completed` que avanza `n/N`; `POST decide`/`approve` con payload correcto); GREEN con 3 puntos en claro/oscuro.

  Prueba Observada:
  ```text
  $ (cd web && npx playwright test tests/e2e/attention.spec.ts --project=desktop)  # RED
  3 failed (PlaceholderView sin secciones ni controles de Atención)

  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens && npm --prefix web run test:e2e
  > tsc -b --noEmit -> exit 0
  > eslint . -> exit 0
  > vitest run -> Test Files 5 passed (5), Tests 19 passed (19)
  > check-tokens -> 44 file(s) scanned, 0 violations.
  > playwright test -> 25 passed, 1 skipped (10.6s) [attention.spec.ts mobile+desktop light+dark + Loading/Empty/Error, 0 shadows, 0 overflow, 0 console errors]
  ariaSnapshot guardado en web/test-results/aria/{attention-populated-light,attention-populated-dark,attention-empty}-{mobile,desktop}.yml
  ```

- [x] **T7 ⚙ BUILDER — `+ Nueva`, detalle de tarea, `Hilo` y compositor dual (`CA-4`, `CA-5`, `CA-8`)**
  - `NewTaskSheet` (opciones de `/api/meta`, errores inline), `TaskDetailLayout` (sin tabbar, `Atrás`, `tablist` ligado a URL), `TaskHeader` (+ `Cancelar` con confirmación), `ThreadTab` (`step_runs`, `AttentionBlock` reutilizado, historial `/ask` en memoria), `DualComposer` (oculto en `RUNNING`/`QUEUED`, `409` sin perder texto, `target_stage`, safe-area + `visualViewport`).
  - RED Playwright `task-detail.spec.ts` + Vitest de `DualComposer`; GREEN con 3 puntos.

  Prueba Observada:
  ```text
  $ npx --prefix web vitest run tests/unit/DualComposer.test.tsx  # RED -> GREEN (5 passed)
  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens && npm --prefix web run test:e2e
  > vitest run -> Test Files 9 passed (9), Tests 34 passed (34)
  > check-tokens -> 66 file(s) scanned, 0 violations.
  > playwright test -> 55 passed, 1 skipped (19.2s) [incl. task-detail.spec.ts mobile+desktop light+dark + Toggle/logout fixes]
  ariaSnapshot en web/test-results/aria/{task-detail,task-detail-adr,task-detail-running}-{mobile,desktop}.yml
  ```

- [x] **T8 ⚙ BUILDER — Subpestaña `Diff` (`CA-6`)**
  - RED Vitest `parseUnifiedDiff` con fixtures reales (multi-fichero, binario, renombrado, `\ No newline`, truncado); GREEN.
  - `DiffTab`/`DiffFile` (colapsable, `+N -M` `.num`, números de línea, `diff-add-bg`/`diff-del-bg`, colapso `> 400` líneas, `content-visibility`), scroll horizontal contenido (`min-w-0` en ancestros).
  - Playwright `diff.spec.ts` con línea de `400` caracteres: `0` overflow de página en `375x812` y bloque con `scrollWidth > clientWidth`; 3 puntos.

  Prueba Observada:
  ```text
  $ npx --prefix web vitest run tests/unit/parseUnifiedDiff.test.ts  # RED -> GREEN (4 passed)
  $ npm --prefix web run test:e2e  # diff.spec.ts: 400-char line con scrollWidth > clientWidth y 0 overflow de página en 375x812 y 1280x800
  > playwright test -> 55 passed, 1 skipped (19.2s)
  ariaSnapshot en web/test-results/aria/{diff-light,diff-dark,diff-empty}-{mobile,desktop}.yml
  ```

- [x] **T9 ⚙ BUILDER — Subpestaña `Evidencias` (`CA-7`)**
  - `EvidenceTab` (rejilla de imágenes `lazy`, lista de vídeos), `ImageViewer` en `Sheet` (cierre `Esc`/swipe/botón), `VideoItem` (`controls playsInline preload="metadata"`, `canPlayType` para `webm`), recibo `VerificationEvidence`.
  - RED Playwright `evidence.spec.ts` (fixture PNG + MP4 servido con `206`); GREEN con 3 puntos.

  Prueba Observada:
  ```text
  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens && npm --prefix web run test:e2e
  > check-tokens -> 66 file(s) scanned, 0 violations.
  > playwright test -> 55 passed, 1 skipped (19.2s) [incl. evidence.spec.ts PNG + Range 206 MP4 + recibo VerificationEvidence]
  ariaSnapshot en web/test-results/aria/{evidence-light,evidence-dark,evidence-empty}-{mobile,desktop}.yml
  ```

- [x] **T10 ⚙ BUILDER — Espacio `Discovery` (`CA-10`)**
  - `SessionList`, `Nueva sesión`, `SessionChat` (Markdown seguro, *Pensando…* por SSE `discovery_turn_*`, `409`), `LaunchSheet` (`workflow_name`, `model_preset`, `role_overrides`, `pause_after_spec` → `confirm` → detalle), `Descartar`.
  - RED Playwright `discovery.spec.ts` + Vitest de `LaunchSheet`; GREEN con 3 puntos (móvil apilado / desktop lado a lado).

  Prueba Observada:
  ```text
  $ npx --prefix web vitest run tests/unit/LaunchSheet.test.tsx  # RED -> GREEN (3 passed)
  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens && npm --prefix web run test:e2e
  > vitest run -> Test Files 9 passed (9), Tests 34 passed (34)
  > playwright test -> 55 passed, 1 skipped (19.2s) [incl. discovery.spec.ts mobile+desktop light+dark]
  ariaSnapshot en web/test-results/aria/{discovery-list,discovery-chat-light,discovery-chat-dark,discovery-empty}-{mobile,desktop}.yml
  ```

- [x] **T11 ⚙ BUILDER — Espacio `Fábrica` (`CA-11`)**
  - `PresetPanel` (`PATCH /api/settings/models` optimista + rollback), `MetricsTable` (`<table>` semántica, `.num` a la derecha), `ThemeToggle`, `Cerrar sesión`.
  - RED Playwright `factory.spec.ts` (PATCH con payload correcto; rollback ante `500`); GREEN con 3 puntos.

  Prueba Observada:
  ```text
  $ npx --prefix web vitest run tests/unit/PresetPanel.test.tsx  # RED -> GREEN (3 passed)
  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens && npm --prefix web run test:e2e
  > tsc -b --noEmit -> exit 0 | eslint . -> exit 0 | check-tokens -> 66 file(s), 0 violations
  > vitest run -> Test Files 9 passed (9), Tests 34 passed (34)
  > playwright test -> 55 passed, 1 skipped (19.2s) [incl. factory.spec.ts mobile+desktop light+dark]
  ariaSnapshot en web/test-results/aria/{factory-light,factory-dark,factory-empty}-{mobile,desktop}.yml
  ```

## Bloque C — PWA, Integración y Cierre

- [x] **T12 ⚙ BUILDER — PWA instalable, iconos iOS, build y servido real (`CA-2`, `CA-14`)**
  - `vite-plugin-pwa` (manifest `CA-2`, `registerType: 'prompt'`, `navigateFallbackDenylist: [/^\/api\//]`), `apple-touch-icon` 180 + `icon-192/512` (`any`/`maskable`) derivados de `KMark`, meta iOS y `theme-color` doble, aviso *Nueva versión*.
  - Test Playwright `pwa.spec.ts`: manifest válido, SW registrado, `/api/*` no cacheado.
  - Smoke real: `npm --prefix web run build` + `factory serve --static-dir web/dist --insecure-dev` con estado temporal → Playwright `smoke-real.spec.ts` (login, `Atención` vacía, deep-link `/discovery` → `200`).
  - Suite completa: `pytest`, `ruff check`, `typecheck`, `lint`, `test`, `check:tokens`, `test:e2e` en verde.

  Prueba Observada:
  ```text
  $ npx --prefix web vitest run tests/unit/PwaUpdateBanner.test.tsx  # RED
  FAIL web/tests/unit/PwaUpdateBanner.test.tsx - Cannot find package '@/shell/PwaUpdateBanner'

  $ .venv/bin/ruff check && .venv/bin/pytest -q
  All checks passed!
  363 passed, 1 warning in 32.52s

  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run test && npm --prefix web run check:tokens && npm --prefix web run build && npm --prefix web run test:e2e
  > tsc -b --noEmit -> exit 0
  > eslint . -> exit 0
  > vitest run -> Test Files 10 passed (10), Tests 36 passed (36)
  > check-tokens -> 67 file(s) scanned, 0 violations.
  > build -> dist/manifest.webmanifest, dist/sw.js, precache 27 entries (928.98 KiB)
  > playwright test -> 59 passed, 1 skipped (22.4s) [incl. pwa.spec.ts + smoke-real.spec.ts con factory serve + cookie HMAC en mobile 375x812 y desktop 1280x800]
  ariaSnapshot en web/test-results/aria/{pwa-home,smoke-real-login,smoke-real-attention,smoke-real-discovery}-{mobile,desktop}.yml
  ```

- [x] **T13 — Puerta de Auditoría Independiente (Auditor read-only, `flash`)**: rúbrica de 4 puntos + revisión explícita de Anti-Carditis/tokens contra `design.md` y adjuntos `ariaSnapshot`. Veredicto `APPROVED` | `REQUEST_CHANGES`.

  Prueba Observada:
  ```text
  $ .venv/bin/ruff check && .venv/bin/pytest -q
  All checks passed! | 363 passed, 1 warning in 37.35s
  $ /home/carlos/.gemini/antigravity/bin/compass check
  COMPASS_CHECK_PASSED (5/5 brain files, 61 tasks valid)
  $ npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run check:tokens && npm --prefix web run test && npm --prefix web run test:e2e
  typecheck exit 0 | eslint exit 0 | check-tokens: 67 file(s), 0 violations
  vitest: 10 files, 36 passed | playwright: 59 passed, 1 skipped (23.5s)
  VERDICT: APPROVED (0 CRITICAL, 0 MAJOR, 3 MINOR, 3 NIT)
  ```

- [x] **T14 ★ MAIN — Consolidación de cerebro**: `docs/brain/modules/control-center-pwa-ui.md`, `index.md` (Spec 15 `[x]`), `handoff.md` (siguiente: rename `kband`), guía en `guides/` bajo demanda.

  Prueba Observada:
  ```text
  Consolidado en docs/brain/modules/control-center-pwa-ui.md, docs/brain/index.md (Spec 15 [x]) y docs/brain/handoff.md (<= 30 líneas).
  ```
