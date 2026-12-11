# Spec 15: `15-control-center-pwa-ui` — `kband` Control Center (PWA)

> Carril: `SDD`. Depende de: Spec 13 (artefactos), Spec 14 (Web API + SSE). Contrato visual: [`docs/brain/design.md`](../../docs/brain/design.md). ADR: [`0003`](../../docs/brain/decisions/0003-control-center-pwa-and-multimedia-evidence.md).

---

## 1. Problema y Alcance Funcional

El operador gobierna la fábrica desde CLI y Telegram, pero Telegram no sirve para revisar diffs largos, conversar en Discovery multi-hilo ni inspeccionar evidencias PNG/MP4. Spec 14 ya expone toda la API (REST + SSE + `Range 206`). Falta la **interfaz**: una PWA instalable en iOS (`375x812`) que escala a escritorio (`1280x800`), con marca **`kband`** desde el primer píxel, construida en `web/` (React + Vite + TypeScript + Tailwind v4 + `vite-plugin-pwa`) y compilada a estáticos servidos por `factory serve --static-dir web/dist` (**sin Node en runtime**).

### 1.1 Mapa de Navegación (Shell modular de 3 espacios)
| Espacio | Ruta | Contenido |
|---|---|---|
| `Atención` (inicio) | `/` | Urgente arriba (ADR/aprobaciones + `RUNNING` en vivo) · lista de tareas recientes con filtros · `+ Nueva` |
| `Discovery` | `/discovery`, `/discovery/:sessionId` | Lista multi-hilo · chat por sesión · sheet *Lanzar a fábrica* |
| `Fábrica` | `/factory` | Preset activo + overrides por rol · métricas comparables por workflow |
| Detalle de tarea | `/tasks/:taskId/(thread\|diff\|evidence)` | Sin barra principal · cabecera de estado · subpestañas `Hilo` · `Diff` · `Evidencias` · compositor dual |
| Login | `/login` | Token → cookie HMAC |

El registro de espacios es **declarativo** (`spaces.ts`: `id`, `label`, `icon`, `path`, `badge?`) para añadir en el futuro `Cerebro` / `Vida` / conectores sin tocar el shell.

### 1.2 Ajustes Backend heredados de Spec 14
1. **`serve_spa` (`adapters/web_api.py`)**: el catch-all `GET /{full_path:path}` intercepta rutas `/api/*`, de modo que un `GET` sobre un endpoint solo-`POST` (p. ej. `/api/tasks/{id}/approve`) responde `404` en lugar de `405`. Debe preservarse el enrutado nativo de Starlette para `/api/*` (`404`/`405` JSON con `detail`) y servir `index.html` solo como fallback de navegación SPA.
2. **`_PathLockRegistry` (`core/discovery.py`)**: la poda por `not lock.locked()` puede expulsar un lock ya entregado a un hilo que aún no lo ha adquirido, permitiendo que dos hilos obtengan mutex distintos para el mismo `repo_path`. Debe pasar a refcounting (adquisición/liberación por context manager) y podar solo entradas con `refcount == 0`.
3. **`GET /api/meta` (`adapters/web_api.py`)**: `get_meta` invocaba `ctx.workflow_loader.list_available(...)` en lugar de `list_workflows(...)` y capturaba `except Exception`, devolviendo un stub de 1 workflow sin `stages`. Corregir a `list_workflows(...)` y estrechar el fallback a `(WorkflowLoadError, OSError)`.

---

## 2. Fuera de Alcance (Non-Goals)
- Rename del paquete Python `compass_factory` → `kband` (tarea mecánica posterior).
- Web Push / notificaciones push iOS (Telegram sigue siendo el canal de alertas).
- Modo offline de datos (el Service Worker solo precachea el shell; `/api/*` nunca se cachea).
- Multiusuario, roles o edición de `factory.yaml` / workflows desde la UI.
- Espacios `Cerebro` / `Vida` / conectores externos (solo se deja el punto de extensión).
- Nuevos endpoints backend más allá de los 3 ajustes de §1.2.

---

## 3. Criterios de Aceptación (`CA-1` a `CA-14`)

### `CA-1` — Autenticación *Fail-Closed*
- Al arrancar, la app llama a `GET /api/auth/me`; si `401`, redirige a `/login` conservando la ruta de retorno.
- `/login` muestra `KMark` + campo de token (`type=password`, `autocomplete=current-password`) y envía `POST /api/auth/login` (`{token}`); error `401` muestra mensaje inline sin revelar detalles.
- Cualquier `401` posterior del cliente API invalida la sesión y vuelve a `/login`. `Cerrar sesión` (en `Fábrica`) llama a `POST /api/auth/logout`.
- El token nunca se persiste en `localStorage`/`sessionStorage` (solo cookie `HttpOnly` del servidor).

### `CA-2` — PWA Instalable e iOS-Ready con Marca `kband`
- `manifest.webmanifest`: `name: "kband"`, `short_name: "kband"`, `display: "standalone"`, `start_url: "/"`, `scope: "/"`, `background_color`/`theme_color` `#FFFFFF`, iconos `192`/`512` (`any` + `maskable`).
- `index.html`: `apple-touch-icon` 180px, `apple-mobile-web-app-capable`, `apple-mobile-web-app-status-bar-style=default`, `viewport-fit=cover`, `theme-color` doble (`media="(prefers-color-scheme: …)"`) actualizado al conmutar tema, `favicon.svg` que se adapta a claro/oscuro.
- Logo `K` con corte diagonal negativo y wordmark `kband` vectorizados como SVG propio (sin raster embebido), usados en cabecera/rail, login, favicon e iconos.
- Service Worker (`vite-plugin-pwa`, `registerType: "prompt"`): precache del shell estático; `navigateFallbackDenylist` incluye `/api/`; aviso discreto *"Nueva versión disponible · Recargar"*.

### `CA-3` — Shell Modular Responsive
- `< 1024px`: barra inferior fija con 3 pestañas (`Atención` · `Discovery` · `Fábrica`), targets `>= 44px`, `padding-bottom: env(safe-area-inset-bottom)`, cabecera con `env(safe-area-inset-top)`.
- `>= 1024px`: rail lateral de `220px` (wordmark, 3 espacios, conmutador de tema) y columna de contenido con anchura de lectura de `design.md`.
- `Atención` muestra contador `.num` con dot `signal-attention` = nº de tareas `AWAITING_APPROVAL` + tareas con `pending_decision`; oculto si `0`.
- Navegación con `role="navigation"` + `aria-current="page"`; la vista de detalle oculta la barra inferior y muestra botón `Atrás`.
- Conmutador de tema `Sistema` / `Claro` / `Oscuro` persistido en `localStorage` y aplicado sin parpadeo (script inline previo al render).

### `CA-4` — Espacio `Atención`
- Sección **Requiere tu atención**: tareas `AWAITING_APPROVAL` y/o con `pending_decision`. Las ADR muestran opciones `1..N` como filas seleccionables (radio accesible) y botón `Decidir` (`POST .../decide {option}`); las aprobaciones muestran `Aprobar` (`POST .../approve {note?}`) y `Pedir cambios` (abre detalle con compositor en modo feedback).
- Sección **En curso**: tareas `RUNNING` como fila viva (dot pulsante, título, repo, etapa actual `n/N`, tiempo transcurrido `.num`, línea de progreso `2px`) actualizada por SSE (`stage_started`/`stage_completed`) y disclosure `Consola` con las últimas líneas de log del stream de la tarea (solo abre el stream de tarea al desplegar).
- Sección **Recientes**: lista con filtros por estado (segmentado: `Todas` · `Activas` · `Completadas` · `Fallidas`) y repo (`GET /api/tasks?status=&repo=&limit=`); cada fila navega al detalle.
- `+ Nueva` abre sheet con `repo_alias`, `title`, `context_brief`, `workflow_name`, `model_preset`, `pause_after_spec`, `depends_on_task_id` opcional (opciones desde `GET /api/meta`); `POST /api/tasks` y navega al detalle creado. Errores `4xx` se muestran inline por campo/mensaje.
- Ninguna de estas secciones usa tarjetas (regla Anti-Carditis de `design.md`).

### `CA-5` — Detalle de Tarea y Subpestaña `Hilo`
- Cabecera: título, dot + label de estado, repo, workflow, preset, coste/tokens/duración `.num`; acción `Cancelar` (confirmación + `POST .../cancel {reason}`) si la tarea no es terminal.
- Subpestañas `Hilo` · `Diff` · `Evidencias` (`role="tablist"`, sincronizadas con la URL).
- `Hilo`: línea temporal en lienzo continuo con `step_runs` (etapa, rol, outcome, duración, coste), bloque ADR/aprobación pendiente (mismas filas que `CA-4`), intercambios `/ask` y `/feedback` de la sesión, y fila viva si `RUNNING`.

### `CA-6` — Subpestaña `Diff`
- Consume `GET /api/tasks/{id}/diff`, parsea el *unified diff* en ficheros y muestra una fila por fichero (ruta truncada por el medio, `+N -M` `.num` coloreados con `signal-pass`/`signal-fail`) colapsable; ficheros `> 400` líneas colapsados por defecto.
- Cada bloque: borde `border-strong`, fondo `surface-subtle`, `JetBrains Mono 13px`, números de línea antiguo/nuevo `.num`, fondo `diff-add-bg`/`diff-del-bg`, cabeceras de hunk en `text-muted`.
- El scroll horizontal queda **contenido en el bloque** (`overflow-x: auto`); la página mantiene `scrollWidth <= clientWidth` en `375px` y `1280px`.
- Estados: sin diff (`Empty`: *"Esta tarea aún no ha producido cambios"*), binarios (`Binary file`), diff truncado por el servidor (aviso).

### `CA-7` — Subpestaña `Evidencias`
- Consume `GET /api/tasks/{id}/artifacts`; agrupa imágenes (`png`/`webp`/`jpg`) en rejilla y vídeos (`mp4`/`webm`) en lista.
- Imágenes con `loading="lazy"` y visor a pantalla completa (sheet/modal con cierre por `Esc`, swipe-down y botón accesible).
- Vídeo inline con `<video controls playsInline preload="metadata">` apuntando a `GET /api/tasks/{id}/artifacts/{path}` (el servidor responde `Range 206`); `webm` se omite con aviso si el navegador no lo soporta (`canPlayType`).
- Muestra el recibo `VerificationEvidence` (`PASS`/`FAIL` + checks) si existe.

### `CA-8` — Compositor Dual (`Preguntar` vs `Pedir cambios`)
- Fijo al pie del detalle (respetando safe-area y teclado iOS) **solo si** la tarea no está `RUNNING`/`QUEUED`; en esos estados se muestra una fila informativa *"El compositor se activa cuando la tarea se detenga"*.
- Control segmentado sobrio: `Preguntar` (read-only, `POST .../ask {question}`, respuesta añadida al `Hilo`) vs `Pedir cambios` (`POST .../feedback {message, target_stage}` con selector de etapa desde las etapas del workflow; reactiva la tarea).
- `409` en `/ask` muestra *"La tarea está en ejecución; vuelve a intentarlo cuando se detenga"* sin perder el texto. Envío con `Enter` en escritorio, `Shift+Enter` nueva línea; botón deshabilitado mientras envía.

### `CA-9` — Tiempo Real SSE con Reconexión
- Una única conexión global `EventSource("/api/events")` (mismas credenciales de cookie) alimenta `Atención`, contador y detalle; los eventos invalidan/actualizan la caché de datos sin recargar la vista.
- El stream de tarea (`/api/tasks/{id}/stream`) solo se abre con la consola desplegada o en detalle `RUNNING`, y se cierra al salir.
- Reconexión: se respeta la reconexión nativa (`Last-Event-ID`); si el `EventSource` queda `CLOSED`, se reabre con backoff exponencial `1s → 30s` reanudando con `?since=` / `?since_event=&since_log=` desde el último cursor visto; al volver a `visible` (`visibilitychange`) o recuperar red (`online`) se reconecta y se re-sincroniza con un `GET`.
- Indicador discreto en cabecera/rail: dot `signal-running` (vivo) · `signal-idle` + texto *"Reconectando…"*.
- Las líneas de log se acotan en memoria (máx. `500` por tarea).

### `CA-10` — Espacio `Discovery`
- Lista de sesiones (`GET /api/discovery/sessions`) con repo, idea inicial, nº de turnos y fecha; `Nueva sesión` (`repo_alias`, `initial_idea` → `POST`).
- Chat por sesión: mensajes de operador alineados a la derecha sin burbujas de color (texto sobre `surface-subtle`, borde `1px`), respuestas del agente a lienzo completo con Markdown seguro (sin HTML crudo); indicador *"Pensando…"* entre `discovery_turn_started` y `discovery_turn_completed`; `409` → aviso de turno en curso.
- Barra fija *Lanzar a fábrica* que abre sheet con `workflow_name`, `model_preset`, `role_overrides` (por rol) y `pause_after_spec` → `POST .../confirm`; tras confirmar navega al detalle de la tarea creada. `Descartar` con confirmación → `POST .../discard`.

### `CA-11` — Espacio `Fábrica`
- Preset activo y overrides por rol desde `GET /api/meta`; cambios vía `PATCH /api/settings/models` (`active_preset`, `clear_preset`, `role_overrides`, `reset_role_overrides`) con confirmación optimista y rollback ante error.
- Métricas comparables por workflow (`GET /api/metrics?repo=&workflow=`) en tabla limpia de divisores `1px`: tareas, tasa de éxito, coste medio, duración media, tokens — todo `.num`, alineado a la derecha.
- Conmutador de tema y `Cerrar sesión`.

### `CA-12` — Cuatro Estados y Cumplimiento de `design.md`
- Toda vista con datos (`Atención` ×3 secciones, `Hilo`, `Diff`, `Evidencias`, `Discovery` lista/chat, `Fábrica`) implementa `Loading` (skeleton con geometría final), `Empty`, `Error` (con `Reintentar`) y `Populated`.
- Cero colores hex o px arbitrarios en `web/src/**/*.tsx` fuera de `tokens.css` (verificado por script `check:tokens`).
- Cero gradientes, sombras en filas o tarjetas flotantes; `prefers-reduced-motion` desactiva pulsos y barridos.

### `CA-13` — Ajustes Backend (`serve_spa`, `_PathLockRegistry` y `/api/meta`)
- Con `static_dir` configurado: `GET /api/tasks/{id}/approve` → `405` JSON; `GET /api/no-existe` → `404` JSON `{"detail": …}`; `POST /api/no-existe` → `404`/`405` JSON; `GET /discovery/abc` → `index.html` (`200`); ficheros estáticos existentes se sirven con su `Content-Type`; las protecciones anti-traversal actuales se mantienen.
- `_PathLockRegistry` garantiza un único mutex por ruta resuelta mientras exista algún poseedor/esperador (refcount `> 0`), poda solo entradas con refcount `0`, y conserva el tope de entradas.
- `GET /api/meta` devuelve los perfiles reales de `WorkflowLoaderPort.list_workflows` con sus `stages` pobladas.

### `CA-14` — Build, Servido y Verificación
- `npm --prefix web run build` genera `web/dist/` (ignorado por Git) servible con `factory serve --static-dir web/dist`; no se requiere Node en runtime.
- `E2E / Browser UI Tests` declarado en `docs/brain/architecture.md` y en verde: `ariaSnapshot` + `0` overflow horizontal en `375x812` y `1280x800` + `0` errores de consola en cada vista.
- `pytest` y `ruff check` sin regresiones; `npm --prefix web run typecheck`, `lint`, `test` y `check:tokens` en verde.

---

## 4. Seams Preliminares
- **Cliente API tipado** (`web/src/api/client.ts`): `fetch` same-origin con `credentials: "include"`, `ApiError {status, detail}`; probado con MSW.
- **Parser de diff** (`web/src/features/diff/parseUnifiedDiff.ts`): función pura `string -> DiffFile[]`; probada con fixtures reales de `diff.patch`.
- **Motor SSE** (`web/src/realtime/eventStream.ts`): clase con `EventSource` inyectable (fake en tests) y reloj inyectable para el backoff.
- **Hooks de datos** (`useTasks`, `useTask`, `useDiscoverySession`, `useMeta`, `useMetrics`): sobre TanStack Query, probados con MSW + Testing Library.
- **Vistas**: Playwright contra `vite preview` con `page.route('/api/**')` y fixtures JSON/SSE deterministas.
- **Backend**: `TestClient` FastAPI (`serve_spa`) y test de concurrencia con hilos reales (`_PathLockRegistry`).
