# Módulo Vertical: `control-center-pwa-ui` (`Spec 15`)

> **Spec de referencia**: [`specs/15-control-center-pwa-ui/spec.md`](../../../specs/15-control-center-pwa-ui/spec.md)  
> **Contrato visual**: [`docs/brain/design.md`](../design.md)  
> **Estado**: Implementado, verificado (`363 passed` Python, `36 passed` Vitest, `59 passed, 1 skipped` Playwright E2E) y auditado en contexto limpio (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
PWA instalable en iOS y escritorio bajo la marca **`kband`**, construida en `web/` (React 19 + Vite 8 + TypeScript `strict` + Tailwind CSS v4 + TanStack Query 5 + React Router 7 + `vite-plugin-pwa`) y compilada a estáticos (`web/dist/`) servidos por `factory serve --static-dir web/dist` sin Node.js en runtime:

1. **Sistema de Diseño `precision-light` y Anti-Carditis (`docs/brain/design.md`)**:
   - Lienzo blanco puro (`#FFFFFF` / negro puro `#000000` en oscuro) con divisores `1px border-subtle` y cero tarjetas redondeadas flotantes, cero franjas laterales ni gradientes.
   - Tokens únicos en `web/src/styles/tokens.css` (`@theme inline`) y barrera estática `web/scripts/check-tokens.mjs` (`0` hex/px arbitrarios fuera de `tokens.css`).
   - Fuentes self-hosted (`@fontsource-variable/inter` y `@fontsource-variable/jetbrains-mono`), `.num` (`tabular-nums`), iconos vectoriales propios (`KMark`, `Wordmark`, `favicon.svg`, `apple-touch-icon.png` 180px y `icon-{192,512}(-maskable).png`) y los 4 estados obligatorios (`Loading`, `Empty`, `Error`, `Populated`) vía `QueryState`.
2. **Shell Modular de 3 Espacios y Autenticación *Fail-Closed***:
   - Registro declarativo en `web/src/shell/spaces.ts`: `Atención` (con contador vivo `useAttentionCount`), `Discovery` y `Fábrica`.
   - Barra inferior fija con `safe-area-inset-bottom` y targets `>= 44px` en `< 1024px`; rail lateral de `220px` en `>= 1024px`. Selector de tema `Sistema / Claro / Oscuro` con script anti-FOUC.
   - `RequireAuth` + `LoginView` (`/login?next=...` sanitizado contra open redirects), cookie `HttpOnly` (cero almacenamiento de tokens en `localStorage`/`sessionStorage`) y logout explícito limpio.
   - Versión nueva (`PwaUpdateBanner`): kband la busca al abrir y cada vez que la app vuelve a verse. No se deja al navegador: un iPhone no la buscó en seis arranques seguidos. Que haya una esperando no basta: el iPhone reinstala la misma, así que la franja sale solo si la página del servidor (`/?now`) usa otros archivos que la abierta, cuando esa versión ya está instalada y si `/sw.js` también los lista. Una caché intermedia puede dar un `sw.js` viejo durante horas: Cloudflare guardó el suyo 4 h el 27-12-2026 y la franja salía sin fin. Con `no-cache` vuelve a preguntar cada vez. No se usan los avisos de `workbox-window`: deja de escuchar tras la primera reinstalación. `/`, `index.html` y `sw.js` van con `Cache-Control: no-cache`. La franja «Recargar» queda siempre arriba; lo fijo o pegajoso de la parte superior empieza debajo con `--update-bar`, también el chat a pantalla completa.
3. **Motor SSE con Reconexión (`web/src/realtime/`)**:
   - `EventStream` con registro explícito de todos los eventos nombrados (`KNOWN_SSE_EVENTS`), backoff exponencial `1s → 30s` (`±20 %` jitter), cursores `?since=` y `?since_event=&since_log=`, resync en `visibilitychange`/`online`, e indicador `ConnectionIndicator`.
   - `useTaskStream` abre `/api/tasks/{id}/stream` bajo demanda con buffer circular de `500` líneas / `200` eventos y estado claveados por `taskId` (reseteo inmediato a vacío/`idle` al cambiar de tarea o deshabilitar el stream, sin `setState` síncrono en `useEffect`).
4. **Espacios Operativos (`Atención`, Detalle de Tarea, `Discovery`, `Fábrica`)**:
   - `Atención`: secciones independientes *Requiere tu atención* (`AttentionBlock` para decisiones ADR `1..N` y checkpoints de aprobación), *En curso* (`LiveRunRow` con etapa `n/N` por SSE, reloj `.num`, `ProgressLine 2px` y `Disclosure` `Consola`), *Recientes* (filtros por estado y repo) y `+ Nueva` (`NewTaskSheet`).
   - Detalle de tarea (`/tasks/:taskId/{thread,diff,evidence}`, sin barra inferior principal): cabecera `TaskHeader` con métricas tabulares `.num` (coste, tokens, duración total de etapas vía `formatDurationSec`, pasos y timestamp) y `Cancelar`, `Hilo` (`step_runs`, etiquetas «Fallo del entorno» y «Comprobación fallida» según `failure_cause` del servidor por registro, `AttentionBlock`, `/ask` en memoria), `Diff` (parser puro `parseUnifiedDiff`, colapso `> 400` líneas, scroll horizontal contenido sin overflow de página), `Evidencias` (recibo `VerificationEvidence`, galería `lazy` + `ImageViewer` pantalla completa, `<video controls playsInline>` sobre HTTP `Range 206`) y `DualComposer` (`Preguntar` vs `Pedir cambios`, preservación de borrador en `409`).
   - `Discovery`: lista multi-hilo + chat Markdown seguro sin HTML crudo + SSE *Pensando…* + `LaunchSheet` (*Lanzar a fábrica*) y `Descartar`.
   - `Fábrica`: `PresetPanel` + overrides por rol con actualización optimista y rollback ante error, `MetricsTable` tabular, `ThemeToggle` y `Cerrar sesión`.
5. **Ajustes Backend Spec 14 + *Agent Eyes* (`CA-13`, `CA-14`)**:
   - `src/compass_factory/adapters/web_api.py`: `StaticFiles` en `/assets` + handler `StarletteHTTPException(404)` preservando `404`/`405` JSON + `Allow` en `/api/*`; corrección `ctx.workflow_loader.list_workflows(...)` en `GET /api/meta` con fallback acotado a `(WorkflowLoadError, OSError)`.
   - `src/compass_factory/core/discovery.py`: `_PathLockRegistry.hold()` con refcounting seguro por ruta.
   - `docs/brain/architecture.md`: activación de `E2E / Browser UI Tests (Agent Eyes)` (`npm --prefix web run test:e2e`) con Playwright `ariaSnapshot`, chequeo `0` overflow en `375x812`/`1280x800` y `0` errores de consola.

---

## 2. Mapa de Archivos Clave
- **Frontend (`web/`)**: `src/api/{client,endpoints,keys,queryClient,types}.ts`, `src/styles/{tokens,app}.css`, `src/brand/{KMark,Wordmark}.tsx`, `src/ui/*`, `src/shell/{AppShell,PwaUpdateBanner,spaces}.ts*`, `src/realtime/{events,eventStream,RealtimeProvider,useTaskStream,status}.ts*`, `src/features/{auth,attention,task,diff,evidence,discovery,factory}/*`, `scripts/check-tokens.mjs`, `vite.config.ts`, `playwright.config.ts`.
- **Tests**: `tests/test_web_spa_fallback.py`, `tests/test_discovery_path_lock_registry.py`, `web/tests/unit/*` (10 suites Vitest+MSW), `web/tests/e2e/*` (12 specs Playwright incluyendo `pwa.spec.ts` y `smoke-real.spec.ts` contra `factory serve`).
