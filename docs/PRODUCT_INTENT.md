# Product Intent Document (PID): Compass Factory

> **Fecha de creación**: 2026-11-15  
> **Autor**: Carlos  
> **Estado**: Borrador inicial de intención y límites (pre-SDD)

---

## 1. Problema y Motivación

Trabajar con agentes de IA en chat local (uno a uno) convierte al humano en el **cuello de botella**: todo depende de estar delante del teclado aprobando pasos, pegando contexto o supervisando tareas mecánicas.

El objetivo de **Compass Factory** es dar el salto desde un *harness* local interactivo (`compass-harness`) hacia una **fábrica remota autónoma, repetible, auditable y open-source**, diseñada para **democratizar las Software Factories para desarrolladores individuales con presupuesto ajustado (10–20 €/mes)** mediante 1 o 2 planes accesibles y una VPS gratuita/barata, manteniendo control humano únicamente donde aporta valor o hay riesgo.

A la vez, se busca que el mismo ecosistema sirva como **Centro de Control personal ("App de Vida")**: un punto único accesible desde el móvil (Telegram inicialmente, con posibilidad de PWA/app propia) donde convivan el estado de todos los proyectos y áreas personales (estudios, gimnasio, planes).

---

## 2. Objetivos Principales

1. **Software Factory Remota, Multi-Metodología y Configurable (`factory.yaml`)**
   - Recibir tareas desde el móvil (Telegram / PWA `kband`), GitHub Issues (`send-to-factory`), errores de producción o —en fase posterior— observadores reactivos y agentes persistentes externos (p. ej. Dots, Muse, Grok Bot, Slack o crons) mediante puertos estándar (webhook/MCP) que solo proponen trabajo en borrador hacia `Discovery`/`Backlog`.
   - Ejecutar el flujo completo de `compass-harness` en bucles autónomos como una Máquina de Estados Finitos:
     - **`SPEC / PLAN`** (p. ej. **Antigravity** con su modelo más capaz) -> **`BUILDER TDD`** en `git worktree` (p. ej. **OpenCode Go + DeepSeek Flash**) -> **Gates Deterministas** (`pytest`, `ruff`, `compass check`) -> **`AUDITOR ARQ/CÓDIGO`** independiente -> **`AUDITOR SEGURIDAD`** (p. ej. **GLM**).
     - **Escalado autónomo**: si el Builder o los Auditores detectan un fallo de diseño/especificación, el flujo puede volver a **`SPEC`** (tope máx. 1–2 escalados) sin intervención manual.
   - **Laboratorio multi-metodología enchufable**: además de `SDD`, soportar perfiles declarativos de flujos agénticos alternativos (p. ej. **`ODD` de Gentle AI** u otras metodologías emergentes) seleccionables por repositorio o por tarea, registrando métricas homogéneas en `factory.db` para comparar qué metodología rinde mejor en la práctica.
   - **Plataforma viva y extensible (catálogo abierto, nunca fijo)**: el núcleo no queda cerrado a las metodologías actuales (`SDD`, `ODD`); cuando surjan nuevas metodologías agénticas, nuevos loops de validación o nuevos proveedores/herramientas, el producto debe poder ampliarse limpiamente enchufándolos mediante contratos declarativos y adaptadores sin reescribir el motor.
   - **Verification Harness y evidencia estructurada (con evolución visual en PWA)**: integrar verificación determinista real en todos los workflows (`test_cmd`, `lint_cmd`, `e2e_cmd` / Playwright), guardarraíl Anti-Gaming sobre `git diff`, grounding *Skeptic* en el Auditor y recibo `VerificationEvidence` + *Exception Reports* en PR/Telegram/CLI; preparado por esquema (`artifacts`) para emitir y revisar evidencias multimedia (pantallazos PNG / vídeos MP4 vía Playwright / *Agent Eyes* / `e2e.com`) en el **Compass Control Center (PWA, Fase 4)**.
   - **Selección remota de modelos y presets + 100 % customización**: en `factory.yaml` cada persona elige qué proveedor/suscripción o API ocupa cada rol (Antigravity + OpenCode, Claude Code + Codex, o APIs directas), pudiendo además consultar y cambiar modelos/presets (`cheap` / `balanced` / `frontier`) desde Telegram o por tarea sin editar archivos por SSH.
   - Diferenciar automáticamente entre tareas de bajo riesgo (auto-PR / auto-merge en proyectos permitidos) y tareas críticas (BD, auth, infra, core o decisiones de arquitectura/ADRs) que requieren aprobación explícita del usuario.

2. **Compatibilidad Total y Alineamiento `compass-harness` (Local) <-> `compass-factory` (Remoto)**
   - **Requisito innegociable**: poder abrir cualquier proyecto (repositorios gestionados por el usuario; lista privada local en `docs/PRIVATE_LOCAL.md`, etc.) en el portátil con Antigravity y `compass-harness`, trabajar manualmente, consolidar el cerebro (`docs/brain/`, `handoff.md`) y hacer `git push`, de forma que la fábrica remota continúe exactamente desde ese estado (y viceversa cuando la fábrica cierre una tarea remota).
   - **Misma filosofía de flujo**: aunque la fábrica añada pasos al pipeline (p. ej. Risk Gate, revisores paralelos o triggers), la forma de especificar (`SDD`/`FTD`), testear (`TDD`), auditar y consolidar conocimiento debe mantenerse alineada con `compass-harness`.
   - **Relación técnica entre ambos repos**: queda abierta para decidir si `compass-factory` invoca directamente a `compass-harness` (vía CLI `compass check` / librería Python) o si comparten un contrato común de archivos y esquemas.

3. **Jerarquía de Cerebros (`Brain` a dos niveles)**
   - **Factory Brain (Macro-Cerebro en Markdown + Git)**: memoria global en texto plano (compatible con Obsidian), versionada en Git como única fuente de verdad. Registra los proyectos activos, su estado, una cola `queue/` etiquetada por entorno (`target: vps | pc`), y en fases posteriores las secciones personales (`00-inbox`, `20-areas` para estudios/gimnasio/planes).
   - **Project Brain (Micro-Cerebro)**: el `docs/brain/` propio de cada repositorio, que sigue siendo la fuente de verdad técnica de ese proyecto concreto; los aprendizajes clave vuelven al `Factory Brain`.

4. **Ecosistema "Asistente Personal / App de Vida" (Prioridad Fase 4, tras validar la Software Factory)**
   - *Prioridad explícita*: el primer objetivo es construir y estabilizar la **Software Factory**; el asistente personal y cerebro de vida se incorporarán después para aprovechar al máximo la VPS 24/7.
   - Poder consultar y actualizar desde Telegram (o una futura app web / Obsidian) temas personales: rutinas de gimnasio, planificación de estudios, lista de la compra/MCPs y estado global de proyectos, además de crons ligeros de resumen diario/semanal.
   - Evolución futura: si se crea una app propia (ej. app de gimnasio), la propia Software Factory puede desarrollarla, mantenerla y conectarla al mismo bot/ecosistema.

5. **Agnosticismo y Adaptabilidad de Modelos (Provider Abstraction)**
   - **Requisito de arquitectura desde el día 1**: la fábrica no puede quedar acoplada a un único proveedor o CLI. Cada rol del flujo (`Spec`, `Builder`, `Código/Arquitectura`, `Seguridad`, `Risk Gate`) debe resolverse a través de una interfaz/adaptador común configurable.
   - **Fase inicial (bajo coste)**: combinar la suscripción actual de **Antigravity (Gemini Pro)** con **modelos chinos económicos** (DeepSeek / GLM vía suscripción o API key con límites de gasto).
   - **Escalabilidad futura**: si el ecosistema madura o genera ingresos, debe ser trivial enchufar suscripciones o planes superiores (p. ej. **Claude** o **Codex** de ~100 €/mes, o APIs *frontier*) en roles concretos sin tocar la lógica del orquestador.

6. **Validación comercial de un primer encargo de pago**
   - Usar kband como herramienta personal para crear y mantener soluciones que generen ingresos. La posible adopción de Factory y Harness como software libre es un objetivo independiente.
   - Investigar pronto cómo conectar las webs de comercios cercanos con asistentes de IA. Enseñar el valor mediante una demostración privada con su oferta pública y medir qué mejora frente a la web actual. Quedan abiertos el sector, la tecnología y la forma de cobro.
   - Mantener como prioridad la mejora de kband. Una ampliación temporal de cuota puede acelerar ambos frentes. El servicio y su mantenimiento deben poder continuar al retirar los planes adicionales. El operador decide sobre gasto y apertura de proyectos.
   - Buscar un primer cobro y comprobar si la entrega se puede repetir con margen antes de invertir en un producto para otros mercados.

---

## 3. Límites y Restricciones de Diseño

### A. Infraestructura (0 €/mes)
- **Servidor**: VPS actual en **Oracle Cloud Infrastructure (Always Free)**, instancia `VM.Standard.A1.Flex` (`aarch64` Arm Neoverse-N1, Ubuntu 24.04 LTS, almacenamiento NVMe, Caddy 2 con TLS automático, Docker Compose).
  - *Estado real medido (`2026-11-18`)*: provisionada actualmente con **1 OCPU** y **`5.8 GiB` RAM** (`4.8–4.9 GiB` libres), **`Swap: 0B`** y disco de `45 GiB` (`6.3 GiB` usados, **`39 GiB` libres**). Se dimensionó así originalmente para `prod-app` (ver `docs/PRIVATE_LOCAL.md` en local), siendo ampliable en la consola de OCI dentro de la cuota Always Free (hasta 4 OCPUs / 24 GB en tenancies anteriores a mediados de 2026, o 1.500 OCPU-h / 9.000 GB-h al mes).
  - *Convivencia con `prod-app` (detalle local en `docs/PRIVATE_LOCAL.md`)*: medido en producción (`docker stats`), `prod-app-backend` consume `~155 MiB` de RAM y `prod-app-caddy` `~13 MiB` (`~168 MiB` totales, `< 0.5%` CPU), por lo que **puede convivir encendido sin necesidad de pararlo**.
  - *Restricción técnica*: todo contenedor o binario desplegado en la VPS debe ser compatible con **ARM64 (`aarch64`)** (ya validado empíricamente para `agy -p` y `opencode run` en `ubuntu:24.04` no-root) y evitar levantar múltiples navegadores headless simultáneos para no saturar RAM. Conviene añadir un swapfile de `2–4 GB` en NVMe y mantener ejecución secuencial (`concurrency = 1`) mientras siga en 1 OCPU.
- **Edge / Frontend (si aplica)**: Cloudflare Pages + Workers (0 €/mes).

### B. Presupuesto de IA (10 – 20 €/mes adicionales objetivo)
- **Suscripción ya disponible**: Plan **Gemini Pro (Antigravity)**. Participa activamente en el bucle remoto como planificador (`SPEC` y escalados de diseño), donde el consumo de llamadas es bajo pero requiere máximo razonamiento.
- **Plan económico para volumen remoto**: tope objetivo de **10 – 20 €/mes** (p. ej. **OpenCode Go ~10 €/mes** o **NaN Builders / Z.ai ~18–20 €/mes**) ejecutando modelos chinos eficientes (**DeepSeek Flash** para Builder/Código, **GLM** para Seguridad/Revisión), aprovechando ventanas de 5 horas y horarios *Off-Peak*.
- **Protección de gasto y ventanas**: todo runner automático debe tener **límite máximo de iteraciones** (máx. 3 ciclos Builder-Auditor y máx. 1–2 escalados a `SPEC` por tarea), **`hard timeout`** y soporte de pausa automática (`PAUSE_COOLDOWN`) cuando se agote una ventana de 5 horas.

### C. Seguridad y Aislamiento (Separación de Dominios)
- **El módulo "App de Vida" y el módulo "Software Factory" deben estar aislados**: el asistente personal (gimnasio, estudios) **no** debe tener acceso a shell, Docker ni llaves SSH de repositorios.
- **La fábrica nunca hace `push --force` ni mergea directo a `main` en repos críticos**: trabaja en ramas `factory/<task-id>` mediante `git worktree`s aislados.
- **Risk Gate determinista**: la decisión de si algo requiere aprobación humana no puede depender solo de un LLM; debe existir una capa de código determinista (rutas protegidas como `migrations/`, `auth/`, `.env`, `cicd/`, tamaño del diff).

---

## 4. Qué NO es este proyecto (Alcance negativo inicial)

- **No** es una "Dark Factory" 100 % ciega desde el día 1 que despliega cambios de backend/BD a producción sin revisión humana.
- **No** busca entrenar ni alojar modelos locales en la VPS (la inferencia siempre es vía API/CLI remota).
- **No** exige construirlo todo a la vez: primero se valida la tubería mínima de software en local, luego se sube a la VPS, y por último se añade Telegram y el módulo de vida.

---

## 5. Decisiones de Diseño Acordadas (`/grill-me` — 2026-11-18)

1. **Validación Fase 1**: *Dogfooding* primero sobre el propio `compass-factory` al completar el bucle base, seguido de la primera feature real externa sobre un repositorio Python externo de prueba (detalle local en `docs/PRIVATE_LOCAL.md`; dominio Python puro con `pytest`, sin dependencias de hardware local/WSL2).
2. **Runtime (`AgentRunner`) y proveedor económico**: Puerto `AgentRunner` con adaptadores CLI `AgyCliRunner` (`agy -p --output-format json --dangerously-skip-permissions`) y `OpenCodeCliRunner` (`opencode run --format json --auto -m <modelo>`). Validación de Fase 1 a coste ~0 € (suscripción Antigravity + modelos gratuitos de OpenCode / API DeepSeek *pay-as-you-go*) antes de contratar plan mensual de 10–20 €.
3. **Convivencia con `prod-app` y VPS**: `prod-app` se mantiene encendido (`~168 MiB` RAM); al pasar a Fase 2 se añadirá Swap (`2–4 GB`) y se podrá escalar la VM en OCI Always Free de `1 OCPU / 6 GB` a `2–4 OCPUs / 12–24 GB`.
4. **Entrega Git (`Risk Gate`) y canales**: En Fase 1, CLI `factory` creando rama `factory/<task-id>` en `git worktree` (con flag opcional `--pr` para Draft PR). En Fase 2–3, Telegram Bot como control principal móvil + PR/Draft PR en GitHub con aprobación por botón inline, **permitiendo `auto_merge_low_risk: true` configurable por proyecto** para que tareas de bajo riesgo en repos no críticos se mergeen directamente sin aprobación humana.
5. **Persistencia dual (`factory.db` vs `Factory Brain`)**: `factory.db` (SQLite WAL) para estado operacional, checkpoints de la FSM, costes y trazas técnicas; `Factory Brain` como **repositorio Git privado independiente en Markdown + YAML** (compatible con Obsidian, configurado vía `brain_path`), manteniendo `compass-factory` 100 % público/open-source. La "App de Vida" v1 (Fase 4) empezará en Markdown dentro de ese Vault privado.
6. **Máquina de estados (FSM), `factory.yaml` y Auditores**: FSM con checkpoint por paso en SQLite (`QUEUED -> WORKTREE_READY -> SPECIFYING -> BUILDING -> CHECKING -> AUDITING -> CONSOLIDATING -> RISK_GATE`, más `PAUSED_COOLDOWN` ante `429` para `factory resume`). Configuración en cascada (`factory.yaml` global + lectura automática de `docs/brain/architecture.md` del repo objetivo + `factory.yaml` opcional por repo). En Fase 1, **1 Auditor Independiente Read-Only** de familia cruzada; revisores paralelos en fases posteriores.
7. **Acoplamiento con `compass-harness` y desglose de Fase 1**: Paquete `compass_factory` (CLI `factory`) que usa los artefactos en disco de `compass-harness` (`docs/brain/`, `specs/<id>/{spec,plan,tasks}.md` con `Prueba Observada:`) e invoca `compass check --path <worktree>` como gate determinista obligatorio (y `compass init --apply` si crea un proyecto nuevo). Fase 1 dividida en 3 Specs verticales: `01-config-and-task-store`, `02-worktree-and-agent-runners`, `03-sdd-pipeline-orchestrator`.
8. **Estrategia Open-Source vs Uso Personal ("Genérico en el contrato, personal en el MVP")**: El código de `compass-factory` nace 100 % parametrizado y sin rutas/credenciales/proyectos personales hardcodeados (`Zero Personal Hardcoding` en `core/`, todo vía `factory.yaml` + `.env` + CLI). Sin embargo, en el MVP solo se implementan los adaptadores concretos de uso real inmediato (`AgyCliRunner` y `OpenCodeCliRunner`), dejando nuevos runners (`claude`, `codex`, K8s, instalador interactivo/Docker Compose plantilla) para cuando el núcleo ya funcione en producción.
9. **Evolución de Visión Fase 3 (`2026-12-02`, actualizada `2026-12-05`) — Laboratorio Multi-Metodología, Verification Harness y Aislamiento Docker**: Se ordena la **Fase 3** en 5 Specs verticales secuenciales: (`08`) `DockerAgentRunner` ARM64 para aislar secretos (`.env`, `GH_TOKEN`) y blindar servicios coexistentes (`prod-app`) mediante límites duros de RAM/CPU antes de introducir nuevas metodologías o navegadores headless; (`09`) sincronización automática `git fetch`/`merge` previo al push (cero `--force`), `depends_on_task_id` y limpieza de worktrees; (`10`) desacoplamiento del orquestador hacia perfiles de workflow enchufables (`sdd`, investigación e integración de `odd` de Gentle AI) con métricas comparables en `factory.db` y selección remota de modelos/presets desde Telegram; (`11`) *Verification Harness* ligero y recibo de evidencia (`e2e_cmd` / Playwright conectado en todos los workflows, Anti-Gaming sobre `git diff` escalando a `HIGH_RISK`, grounding *Skeptic* en Auditor y `VerificationEvidence` + *Exception Reports* en SQLite/`events.jsonl`/PR/Telegram/CLI, dejando el contrato `artifacts` listo para evidencias visuales PNG/MP4 en Fase 4 PWA); y (`12`) adaptadores extra (`ClaudeCliRunner`, `CodexCliRunner`), triggers de GitHub Issues y onboarding de repositorios externos reales (lista local en `docs/PRIVATE_LOCAL.md`, *dogfooding* `compass-factory`).
10. **Ambición de Producto a Medio Plazo (`2026-12-04`) — Compass Control Center (PWA), Branding y Empaquetado Open-Source**:
    - **Compass Control Center (PWA a coste 0 €)**: construir una interfaz web propia instalable como app en iOS/Android/Desktop (*Add to Home Screen*, sin cuenta de Apple Developer ni servidores adicionales, servida vía Caddy en la VPS o Cloudflare Pages gratuito con acceso privado mediante Tailscale/auth). Mantendrá Telegram como canal ligero de alertas y aprobaciones rápidas, mientras la PWA ofrecerá una UX y estética al nivel de apps agénticas modernas: chat interactivo con streaming en tiempo real, selector agnóstico de repo/metodología/proveedor/modelo, tarjetas estructuradas para decisiones del harness, visor de diffs coloreados y **validación visual con evidencias multimedia (capturas PNG / vídeos MP4 vía Playwright / *Agent Eyes* / `e2e.com`)** acopladas sobre el contrato `VerificationEvidence.artifacts` de la Spec 11.
    - **Branding, Web Pública y Empaquetado Open-Source**: definir identidad visual propia y lanzar una web explicativa del proyecto (alojada en la VPS o en Cloudflare Pages gratuito), acompañada de un repositorio público en GitHub limpio, documentado y empaquetado para que cualquier usuario con VPS/servidor propio y sus suscripciones de agentes pueda instalar y operar su propia fábrica autónoma.
    - **Preparación del motor desde Fase 3**: los componentes de Fase 3 evolucionarán emitiendo estados/eventos estructurados y salidas CLI `--json` para poder acoplar esta PWA como un adaptador de entrada más sobre `SQLite WAL` + `events.jsonl` sin modificar el dominio hexagonal.
11. **Arquitectura y Troceo de Fase 4 (`/grill-me` — 2026-12-09) — Compass Control Center (PWA) y Evidencia Visual Multimedia**:
    - **Troceo vertical en 3 Specs SDD** (posponiendo empaquetado open-source / concurrencia `> 1` / web pública / `Factory Brain` al bloque posterior para validar primero el Control Center real):
      - **Spec 13 (`13-multimedia-evidence-and-artifact-store`)**: cierre de validación visual multimedia (`COMPASS_ARTIFACTS_DIR` + recolección segura de PNG/MP4/WebM tras `e2e_cmd`, almacén persistente `<state_dir>/artifacts/<task_id>/` con límites de tamaño y poda en `WorktreeHygieneService`, snapshot acotado de *unified diff* para visor post-poda, población real de `VerificationEvidence.artifacts` y visibilidad en CLI `--json`).
      - **Spec 14 (`14-control-center-api-and-streaming`)**: adaptador de entrada HTTP + SSE (`factory serve`, dependencia opcional `.[web]` con FastAPI/Uvicorn) sobre el mismo núcleo hexagonal (`SQLite WAL` + `events.jsonl`), con **streaming híbrido SSE** (eventos de etapa `stage_started`/`stage_completed` + líneas/NDJSON en vivo del runner como consola desplegable opcional), servicio de artefactos con soporte HTTP `Range` (`206 Partial Content` para MP4 en iOS Safari), `DiscoveryService` multi-hilo, visor de diffs, tarjetas de aprobación/ADR y autenticación *fail-closed*.
      - **Spec 15 (`15-control-center-pwa-ui`)**: precedida obligatoriamente por el **UI Design Gate** (`ui-design` → `docs/brain/design.md` + `e2e_cmd` con Playwright en `docs/brain/architecture.md`). Frontend PWA en **React + Vite + TypeScript + Tailwind CSS v4** (`web/`) compilado a estáticos servidos directamente por `factory serve` (0 Node.js en runtime en la VPS ARM64), con chat multi-turno Discovery/Feedback, tarjetas limpias de progreso en vivo, tarjetas de decisión ADR/aprobación, visor de diffs coloreados, galería multimedia PNG/MP4 y selector de repo/workflow/modelo.
    - **Exposición remota y seguridad a coste 0 € (agnóstico y reutilizable)**: `factory serve` escucha únicamente en `127.0.0.1:8787` con autenticación propia *fail-closed* (`COMPASS_WEB_TOKEN` / cookie `HttpOnly; Secure; SameSite=Strict` + soporte Bearer). En la VPS ARM64 se expondrá a coste 0 € mediante **reverse proxy Caddy compartido en puerto `443` (Virtual Hosting por dominio aislado de `prod-app`) detrás de Cloudflare Proxy + Cloudflare Access (Zero Trust Free)** sobre dominio gratuito con Nameservers personalizables (p. ej. `.dpdns.org`), manteniendo la app 100 % agnóstica para que cualquier self-hoster elija Caddy, Cloudflare Tunnel o Tailscale Serve sin tocar código.
12. **Visión Futura — Fase 5 (`2026-12-14`) — Fábrica Reactiva en Modo Borrador y Puerta Abierta a Agentes Persistentes Externos** *(pospuesta hasta completar los Bloques 2–4 de verificación por criterio, `WOULD_AUTO_MERGE` calibrado y `factory bench` / automejora offline del arnés)*:
    - **Mantenimiento reactivo en modo borrador**: añadir observadores/triggers ligeros (errores nuevos en logs/VPS, GitHub Issues sin clasificar, alertas de dependencias) que lancen automáticamente una fase read-only de `Discovery`/diagnóstico y dejen tarjetas listas en **Backlog / Atención** de `kband` con causa probable y acción de 1 toque — nunca modificando ni desplegando nada sin pasar por `RiskGate` y las pruebas deterministas.
    - **Integración agnóstica con agentes persistentes (*always-on*) externos (Dots, Muse, Grok Bot, Slack, etc.)**: estos agentes **no** sustituyen a los runners headless del pipeline (`Builder`/`Verify`/`Auditor`), sino que se conectan opcionalmente como **disparadores de entrada** a través de una interfaz estándar (webhook / MCP / GitHub Issue) para encolar propuestas en `Discovery`/`Backlog` bajo las mismas reglas de aislamiento, verificación y aprobación de la fábrica.
    - **Regla de foco**: esta evolución queda registrada en `docs/brain/deferred.md` y no se implementa hasta consolidar la autonomía calibrada y la mejora recursiva offline (Bloques 2–4).

## 6. Prioridades acordadas el 22 de diciembre de 2026

El [backlog de los bloques 3 y 4](brain/backlog.md) actualiza el orden de validación de la sección 5. Empezar con el historial propio y entornos desechables. El objetivo es entregar desde Discovery hasta el despliegue con el menor número de intervenciones posible dentro de un alcance, entorno y presupuesto autorizados. Reservar las consultas para decisiones nuevas, riesgos sin autorización y excepciones que la fábrica no pueda resolver.

La fábrica podrá proponer y construir mejoras propias y del arnés. Su fusión requiere siempre aprobación explícita del operador sobre la revisión concreta. El tamaño del cambio será una señal contextual junto al impacto, la reversibilidad y la evidencia. La sustitución de la regla actual de 400 líneas está pendiente de calibración.
