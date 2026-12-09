# ADR 0003: Compass Control Center (PWA), Streaming Híbrido SSE, Almacén de Artefactos y Reverse Proxy Agnóstico

- **Estado**: Aceptado
- **Fecha**: 2026-12-09
- **Contexto**: Decisiones arquitectónicas irreversibles para la Fase 4 acordadas tras el cierre de Fase 3 (`Specs 08–12`) y la sesión `/grill-me` de diseño.

---

## 1. Contexto
Con el núcleo hexagonal de Fase 1–3 estable (`302 passed`), el operador controla la fábrica desde CLI y Telegram. Telegram funciona muy bien para alertas rápidas y botones de 1 toque, pero limita la revisión de diffs largos, el chat interactivo de diseño (`DiscoveryService`) y la inspección visual multimedia (capturas PNG y vídeos MP4 de Playwright / *Agent Eyes* / `e2e.com`).

Se necesita construir el **Compass Control Center** como una PWA instalable a **coste 0 €** en iOS/Desktop, desplegable en la misma VPS ARM64 que convive con servicios existentes (`prod-app`), sin engordar el núcleo CLI/worker y manteniendo el diseño 100 % open-source y reutilizable (*Zero Personal Hardcoding*).

---

## 2. Decisiones Adoptadas

1. **Almacén Persistente de Artefactos Visuales y Diffs (`ArtifactStorePort`) Desacoplado del Worktree**:
   - Los worktrees de Git son efímeros (`factory prune` los elimina tras completar/cancelar tareas), por lo que las evidencias visuales (`*.png`, `*.webp`, `*.mp4`, `*.webm`) generadas durante `e2e_cmd` y el *unified diff* de revisión no pueden depender de la vida útil del worktree.
   - Se define un puerto `ArtifactStorePort` con adaptador local en `<state_dir>/artifacts/<task_id>/`, límites estrictos de tamaño/cantidad, protección anti-*path-traversal*, población real de `VerificationEvidence.artifacts`, captura del *unified diff* acotado y poda coordinada en `WorktreeHygieneService`.
   - El contrato de recolección es **agnóstico de herramienta E2E**: inyecta `COMPASS_ARTIFACTS_DIR` en el entorno de `e2e_cmd` y recolecta de forma determinista los ficheros multimedia válidos tanto desde ese directorio como desde rutas estándar de evidencia (`test-results/`, `playwright-report/`), soportando Playwright, *Agent Eyes* o `e2e.com` sin acoplar el motor.

2. **Adaptador Web API en Python como Extra Opcional (`factory serve`, `.[web]`)**:
   - El servidor HTTP del Control Center se implementa como un **adaptador de entrada delgado** (`adapters/web_api.py` + `cli.py` `factory serve`) sobre los mismos puertos y servicios de `core/` (`SqliteTaskStore` en WAL, `SddPipelineOrchestrator`, `DiscoveryService`, `ArtifactStorePort`, `WorkflowLoaderPort`).
   - Las dependencias web (`fastapi`, `uvicorn`) se declaran como extra opcional `.[web]` en `pyproject.toml`, evitando imponer peso innecesario a instalaciones CLI/worker puras.
   - El servicio de artefactos multimedia implementará soporte HTTP `Range` (`206 Partial Content`) para reproducción fluida de MP4/WebM en Safari iOS PWA.

3. **Streaming Híbrido SSE + REST (Sin WebSockets)**:
   - Se descartan WebSockets bidireccionales y el streaming token-a-token forzado vía PTY sobre CLIs externos (`agy`, `opencode`, `claude`, `codex`) por fragilidad frente a buffering y actualizaciones de cada CLI.
   - Se adopta **REST (`POST`/`GET`) + SSE (`text/event-stream`)**:
     - Emisión de eventos de ciclo de vida granulares (`stage_started`, `stage_completed`, etc.) en `events.jsonl` para renderizar tarjetas limpias de progreso en tiempo real.
     - Captura incremental por líneas/NDJSON del subproceso cuando el runner lo emite, expuesta en un desplegable opcional de consola/actividad sin ensuciar la vista principal ni bloquear runners que solo emiten JSON al final.
     - Foco prioritario de UX en fluidez de chat multi-turno (`DiscoveryService` y `feedback`), tarjetas de aprobación/ADR, visor de diffs y galería visual.

4. **Frontend PWA en React + Vite + TypeScript + Tailwind CSS v4 (`web/`) Servido Estáticamente**:
   - La interfaz vive en `web/` y compila a un bundle estático (`dist/`) con `manifest.webmanifest` y Service Worker (`vite-plugin-pwa`).
   - En producción, **`factory serve` entrega el bundle estático directamente**: **no corre Node.js en runtime en la VPS ARM64**, preservando la huella de RAM.
   - Antes de implementar la Spec 15 (PWA UI), se aplicará obligatoriamente el **UI Design Gate** (`docs/brain/design.md` vía skill `ui-design` + configuración real de `e2e_cmd` con Playwright en `docs/brain/architecture.md`).

5. **Seguridad *Fail-Closed* y Exposición Agnóstica (Reverse Proxy Caddy / Cloudflare Access a 0 €)**:
   - `factory serve` enlaza por defecto en `127.0.0.1:8787` y exige autenticación explícita (*fail-closed* mediante `COMPASS_WEB_TOKEN` -> sesión en cookie `HttpOnly; Secure; SameSite=Strict` + soporte `Authorization: Bearer`, salvo flag explícito `--insecure-dev` restringido a localhost).
   - La exposición HTTPS pública (obligatoria para instalación PWA en iOS) queda fuera del dominio Python: el despliegue de referencia a coste 0 € emplea **reverse proxy Caddy compartido en puerto `443` (Virtual Hosting aislado por dominio, con `flush_interval -1` para SSE) detrás de Cloudflare Proxy + Cloudflare Zero Trust Access (Free)** sobre dominio gratuito con Nameservers personalizables (p. ej. `.dpdns.org`), siendo 100 % intercambiable por Cloudflare Tunnel (`cloudflared`) o Tailscale Serve sin tocar código.

---

## 3. Consecuencias
- La Fase 4 se divide en **3 Specs SDD verticales secuenciales**:
  1. `13-multimedia-evidence-and-artifact-store`
  2. `14-control-center-api-and-streaming`
  3. `15-control-center-pwa-ui`
- El empaquetado open-source completo (`docker-compose` plantilla, web pública/branding), la concurrencia `> 1` y el módulo `Factory Brain` / App de Vida quedan diferidos a un bloque posterior una vez validado el Control Center en uso real.
- `DiscoveryStorePort` se extenderá de forma retrocompatible para soportar múltiples sesiones identificadas por `session_id` desde la PWA sin alterar el comportamiento de sesión única por `chat_id` en Telegram.
