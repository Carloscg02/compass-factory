# Notas de Investigación Técnica (Base de Referencia)

> Síntesis de la investigación previa sobre **RSC Factory**, economía de tokens de **Gentle AI / DeepSeek** y ejecución remota de **Antigravity (`agy`)**.

---

## 1. Arquitectura de Referencia: RSC Software Factory

Una AI Factory es cualquier proceso **repetible** y **auditable** compuesto por tres tipos de pasos:
1. **Pasos deterministas (Código)**: siempre hacen lo mismo (`git worktree`, `pytest`, linters, `compass check`, hooks de rutas).
2. **Pasos con Agentes**: razonamiento dependiente del input, consultando siempre el **Brain** antes de actuar.
3. **Aprobación Humana**: puerta obligatoria cuando el riesgo supera el umbral.

### Pipeline base de Software Factory
1. **Entrada unificada**: error de producción (Sentry), GitHub Issue, o tarea enviada por el usuario (Telegram/voz/CLI).
2. **Spec Writer**: consulta el `Project Brain` y redacta `spec.md` / `tasks.md` (SDD/FTD).
3. **Builder (TDD)**: crea un `git worktree` y rama aislada, consulta el `Brain` y desarrolla con `RED -> GREEN -> REFACTOR`.
4. **Revisores en paralelo con contexto limpio y diversidad de modelos** (para evitar *self-bias*):
   - Revisor de Seguridad (familia de modelo distinta al Builder).
   - Revisor de Código / Arquitectura (modelo rápido comprobando reglas del `Brain`).
   - Revisor de UX / UI (activado *Just-In-Time* solo si el diff toca frontend).
5. **Approver + Bucle de corrección**: agrupa los feedbacks; si hay `REQUEST_CHANGES`, devuelve al Builder hasta pasar o agotar el límite de intentos.
6. **Risk Gate**: código determinista + modelo fuerte deciden `AUTO_PR` vs `HUMAN_APPROVAL`.
7. **Trazabilidad (Auditabilidad)**: cada paso guarda su entrada, salida, coste y resultado en SQLite por `task_id`.

---

## 2. Economía de Tokens y Model Routing (~20 €/mes)

### Por qué funciona el presupuesto bajo con modelos chinos
- **Gentle AI / Nan Builders (~20 €/mes)** o **Z.ai Coding Plan (~18 $/mes Lite)** ofrecen bolsas enormes de tokens en modelos rápidos de código (**DeepSeek Flash**, **GLM Flash**).
- **API oficial de DeepSeek (*pay-as-you-go*)**: cuenta con dos multiplicadores clave para harnesses de código:
  - **Prompt Caching automático**: en agentes de código, el 80–95 % del input es contexto repetido (`AGENTS.md`, `brain/`, archivos). Con *cache hit*, el coste de entrada cae drásticamente (~0.003–0.006 $/1M tokens en Flash; ~0.022–0.044 $/1M en Pro).
  - **Tarifa Off-Peak (50 % de descuento)**: fuera de horas pico laborables UTC y fines de semana completos.

### Uso remoto de Antigravity (`agy`)
- Soporta modo **headless** para pipelines: `agy -p "..." --output-format json` (o `stream-json`).
- **Verificado en vivo en ARM64 (`2026-11-18`, versión `1.5.11`)**: en cuentas personales `--mode auto` emite un aviso de no disponibilidad y revierte a modo por defecto, pero `--dangerously-skip-permissions` **sí habilita** la edición y ejecución autónoma de herramientas en `-p` sin bloqueo interactivo dentro del contenedor aislado.
- Soporta autenticación por **SSH** (genera URL OAuth PKCE para abrir en navegador local o pegar el código, persistiendo el token en `~/.gemini/antigravity-cli/`) o vía `GEMINI_API_KEY` (`modelProvider: "gemini"` en `settings.json`).
- Soporta daemon de control remoto (`agy remote-control start`, requiere versión CLI `>= 1.1.20` en Linux headless).
- *Nota de cuota*: el plan Gemini Pro de consumidor tiene límites de tasa pensados para uso interactivo; para bucles nocturnos o paralelos intensivos conviene descargar el volumen en APIs económicas con *hard cap*.

### Matriz sugerida de Model Routing

| Rol en la Fábrica | Modelo recomendado | Motivo |
| :--- | :--- | :--- |
| **Arquitecto / Spec Writer** | Antigravity (Gemini Pro) o DeepSeek Pro | Máxima calidad de diseño; consume pocos tokens frente al Builder. |
| **Builder TDD (bucle código/tests)** | DeepSeek Flash / Pro o GLM Flash | Consume el 80–90 % de los tokens; muy rápido y baratísimo con caché. |
| **Revisor de Código / Arquitectura** | DeepSeek / GLM | Verifica reglas del `Brain` y limpieza de código a coste casi nulo. |
| **Revisor de Seguridad / Risk Gate** | Familia distinta al Builder (Gemini / otro) | Evitar que el mismo modelo apruebe sus propios fallos. |
| **Revisor Visual UI** | Modelo con visión / Playwright (solo si cambia UI) | Evita gastar RAM ARM64 en navegador headless cuando no hace falta. |

---

## 3. Patrones Contrastados de la Industria (ByteGrad, Codemancers, Warp)

1. **El MVP ganador para *solo builders* (Patrón *ByteGrad*)**:
   - Trigger simple (GitHub Issue con etiqueta `send-to-factory` o mensaje de Telegram) -> Planificador *frontier* -> Implementación barata con **DeepSeek Flash** -> Checks deterministas (`pytest`, linter, build) -> **Draft PR** en GitHub (nunca merge directo a `main`).
   - Lección de *Warp*: evitar pipelines pesados con modelos *frontier* en cada paso (llegaron a gastar **80 $/PR** al inicio); para un desarrollador individual, mantener el flujo ligero es clave.
2. **Seguridad y límites en la VPS**:
   - Usuario sin `sudo` dentro de contenedores Docker aislados; PAT/Deploy Keys de GitHub con permisos mínimos y ramas `main` protegidas.
   - **`Hard timeout` estricto** (p. ej. 10 minutos por ejecución) para cortar bucles descontrolados.
3. **Regla de familias cruzadas y límite anti-"Sheldon" (*Codemancers*)**:
   - El Auditor debe ser de una **familia de modelos distinta** al Builder para evitar sesgos de auto-aprobación.
   - Tope duro de iteraciones (3–5 rechazos máximo) para evitar que revisores hipercríticos atrapen el flujo en bucles infinitos.
4. **"Factories as Code" (`factory.yaml`, *Warp*)**:
   - Declarar por proyecto qué modelo/runner ejecuta cada fase, timeouts, comandos deterministas obligatorios y rutas protegidas que exigen aprobación humana.

---

## 4. Integración Híbrida: APIs + Suscripciones Docker (`AgentRunner`)

Para combinar **APIs económicas** (DeepSeek, GLM, OpenRouter/LiteLLM) y **suscripciones empaquetadas en Docker** (`agy -p`, `claude -p`, `codex exec`) de forma intercambiable en el mismo pipeline:

- **Contrato único (`AgentRunner`)**: todos los ejecutores se abstraen detrás de una misma interfaz `run(workspace_dir, prompt, timeout_sec) -> RunResult(exit_code, output, artifacts)`.
- **Comunicación por disco, no en memoria**: los pasos no se llaman entre sí por SDKs propietarios; colaboran leyendo y escribiendo en el mismo **`git worktree`** (`docs/brain/`, `specs/<id>/spec.md`, código, `test-report.txt`, `audit.json`).
- **Aislamiento y Fallback**: cada contenedor de suscripción monta únicamente su volumen de auth y el `worktree` de la tarea. Si una suscripción falla por cuota o caducidad de OAuth, el orquestador puede hacer *fallback* a un runner por API.
- **Gestión de Ventanas de 5 Horas (`PAUSE_COOLDOWN`)**: los planes económicos (`OpenCode Go` ~$10/mes con ~$100 de valor en DeepSeek Flash, `Z.ai Lite` ~$18/mes, `NaN Builders` ~20 €/mes) operan con ventanas móviles de 5 h (20 % del cupo mensual) y semanales (50 %). Ante un `429 / Window Exhausted`, el orquestador **no falla la tarea**: la pausa en SQLite (`RETRY_AFTER`) y la reanuda al abrir la siguiente ventana (aprovechando además el 50 % de descuento *Off-Peak* fuera de horas pico de Asia).
- **Verificación Día 1 (COMPLETADA el `2026-11-18`)**: comprobada con éxito la compatibilidad nativa **ARM64 (`aarch64`)** de `agy` (`1.5.11`) y `opencode` (`1.19.6`) en Docker `ubuntu:24.04` bajo usuario no-root (`uid=1000`), tanto en inferencia JSON como en escritura autónoma de archivos (ver Sección 6).

### Opciones abiertas de Runtime para el Builder (a decidir al arrancar)
| Opción | Ventajas | Contras / Riesgos |
| :--- | :--- | :--- |
| **OpenCode** | Open-source, multi-proveedor (DeepSeek/GLM/Gemini/etc.), soporte nativo **ACP** y puentes de Telegram existentes. | Dependencia externa; menos control fino sobre cada llamada interna. |
| **DeepSeek Harness (`dsh`)** | Open-source (MIT) oficial de DeepSeek, arquitectura de plugins. | Más enfocado al ecosistema DeepSeek; madurez/soporte multi-proveedor menor que OpenCode. |
| **Runner propio en Python** | Control total de prompts, *tools*, presupuesto y trazas en SQLite; 100 % nativo con `compass-harness`. | Más código inicial que mantener (bucle de tool-calling). |

---

## 5. Hoja de Ruta Incremental (4 Fases)

1. **Fase 1 — Runner Headless Local (`compass run`)**
   - Ejecutar una sola tarea de extremo a extremo en local usando `git worktree`, adaptador `AgentRunner` (APIs económicas + opción CLI), `pytest` + `compass check`, Auditor y trazas en SQLite.
2. **Fase 2 — `factory.yaml` + Risk Gate + Despliegue en Oracle VPS**
   - Reglas deterministas por ruta/tamaño de diff, contenedor Docker ARM64 sin `sudo` con cola de tareas en SQLite y salida a **Draft PR** en ramas `factory/*`.
3. **Fase 3 — Centro de Control en Telegram**
   - Bot con notificaciones de veredictos, logs resumidos, entrada de tareas por texto/voz y botones inline (`Aprobar Merge` / `Descartar`).
4. **Fase 4 — Paralelismo, Revisores Especializados y Asistente / Cerebro Personal (Vault Git)**
   - Múltiples `worktree`s concurrentes, revisor de seguridad/UX/UI dedicado.
   - Incorporación del **Second Brain en Markdown + Git** (compatible con Obsidian: `00-inbox`, `10-proyectos`, `20-areas`, `queue/` con tareas `vps | pc`), sincronización con el PC local al encenderlo, crons de digest diario/semanal hacia Telegram y módulo aislado (sin acceso a shell de repos) para estudios, gimnasio y recados/MCPs.

---

## 6. Verificación Empírica en Vivo — VPS Oracle ARM64 (2026-11-18)

Pruebas ejecutadas directamente sobre la VPS (`<user>@<VPS_IP>`; acceso privado local documentado en `docs/PRIVATE_LOCAL.md`, ignorado por Git) dentro de contenedores efímeros `docker run --rm ubuntu:24.04` bajo usuario no-root (`uid=1000(ubuntu)`), dejando posteriormente el servidor limpio (`docker rmi ubuntu:24.04`, 0 archivos residuales).

### Baseline Real de la VPS
- **Arquitectura / CPU**: `aarch64` (`Arm Neoverse-N1`), **1 OCPU** asignada actualmente (provisionada intencionadamente así para `prod-app`; ampliable en OCI Always Free hasta `4 OCPUs / 24 GB`).
- **Memoria y Swap**: `5.8 GiB` total (`4.8–4.9 GiB` disponibles en reposo) · **`Swap: 0B`**.
- **Disco (`/dev/sda1`)**: `45 GiB` total (`6.3 GiB` usados, **`39 GiB` libres**, `14%`).
- **Consumo real de servicios activos (`docker stats`, detalle real en `docs/PRIVATE_LOCAL.md`)**:
  - `prod-app-backend`: `~155 MiB` RAM, `0.26%–0.32%` CPU.
  - `prod-app-caddy`: `~13 MiB` RAM, `0.20%–0.44%` CPU.
  - Total `~168 MiB` RAM: **no es necesario apagar `prod-app`**.

### Benchmarks en Contenedor `ubuntu:24.04` ARM64 (no-root `ubuntu`)
1. **Antigravity CLI (`agy 1.5.11`, `linux_arm64`)**:
   - Binario Go nativo (`241 MiB` en disco; `ldd` solo contra `glibc` estándar).
   - Con sesión OAuth montada en `~/.gemini/antigravity-cli/` (`antigravity-oauth-token`, `antigravity_state.pbtxt`, `jetski_state.pbtxt`), `agy models` (`exit 0`) autenticó y listó **18 modelos** (`gemini-4-argon-*`, `gemini-4-hydrogen-*`, `gemini-pro-orchestrator-g1-pro`, `gemini-3.8-flash-*`, `claude-opus-5-5-*`, `claude-sonnet-5-5-*`, `gpt-oss-120b-medium`).
   - **Inferencia JSON pura** (`agy -p ... --model gemini-3.8-flash-low --output-format json`): `exit 0`, `6.16 s` wall-clock (`1.77 s` turno), `0.46 s` user + `0.14 s` sys CPU, **pico RAM RSS `244.5 MiB` (`250,368 KB`)**.
   - **Escritura autónoma de archivos en workspace** (`--mode auto --dangerously-skip-permissions`): `exit 0`, creó el archivo objetivo y devolvió JSON válido en `6.46 s` wall-clock (`4.34 s` turno), **pico RAM RSS `246.0 MiB` (`251,900 KB`)**.
   - **Hallazgo crítico**: en cuentas personales, `--mode auto` emite `warning: --mode auto is not available for this account; continuing in the default mode`, pero **`--dangerously-skip-permissions` sí habilita** la edición y ejecución autónoma de herramientas sin bloqueo interactivo dentro del contenedor aislado. También soporta conexión por API directa con `GEMINI_API_KEY` (`modelProvider: "gemini"` en `settings.json`). En modo headless conviene pasar `--print-timeout <N>s` y `stdin=DEVNULL` (si caduca OAuth, intenta leer código por `stdin`), y en modo solo lectura usar `--sandbox`.
   - **Contrato JSON observado (`agy -p --output-format json`)**:
     - Éxito: `{"conversation_id":"...","status":"SUCCESS","response":"...","duration_seconds":4.34,"num_turns":1,"usage":{"input_tokens":10889,"output_tokens":45,"thinking_tokens":0,"cache_read_tokens":6698,"total_tokens":10934}}`.
     - Error (p. ej. auth): `{"conversation_id":"","status":"ERROR","response":"","error":"authentication failed or timed out",...}`.
2. **OpenCode CLI (`opencode 1.19.6`, `linux-arm64`)**:
   - Binario `203 MiB` (`ldd` solo contra `glibc` estándar); `481 MiB` totales en `/home/ubuntu` con ambos CLIs instalados.
   - `opencode run --format json --auto`: `exit 0`, creó archivo autónomamente y emitió stream NDJSON completo (`cost: 0` en modelo gratuito `big-pickle`) en `8.84 s` wall-clock, consumiendo **`773.7 MiB` RAM RSS (`792,240 KB`)** y **`7.13 s` user + `1.11 s` sys CPU** (~3.1× más RAM y ~13× más CPU que `agy` por su runtime JS/Bun).
   - **Contrato NDJSON observado (`opencode run --format json`)**: eventos línea a línea con `type`: `"step_start"`, `"tool_use"`, `"text"` (`part.text`) y `"step_finish"` (`part.tokens.input`, `part.tokens.output`, `part.tokens.cache.read`, `part.cost`).
   - `opencode models` incluye modelos gratuitos integrados (`opencode/deepseek-v4.1-flash-free`, `opencode/big-pickle`, `opencode/beam-free`, etc.).

### Implicaciones de Diseño para Fase 2 (VPS)
1. **Imagen ARM64 pre-horneada (`compass-runner:arm64`)**: preinstalar `agy` y `opencode` bajo usuario no-root `ubuntu` (`uid=1000`) para evitar descargar `~450 MiB` por tarea.
2. **Solo 2 volúmenes Docker (`-v`) en contenedores `--rm`**:
   - Credenciales y estado persistentes (`~/.gemini/antigravity-cli`, `~/.config/opencode` / `~/.local/share/opencode`) para que el login OAuth sobreviva entre ejecuciones.
   - El `git worktree` de la tarea concreta montado en `/workspace`.
3. **Resiliencia en recursos**: añadir `2–4 GB` de Swap en NVMe antes de desplegar en producción, mantener ejecución en serie (`concurrency = 1`) mientras la VPS tenga `1 OCPU`, y escalar en OCI hacia `2–4 OCPUs / 12–24 GB` al activar concurrencia.
4. **Orquestación de contenedores**: usar `DockerRunner` (`docker run --rm`, `0 MB` en reposo) para el MVP (Fases 1–2), dejando un posible `K8sJobRunner` (sobre **K3s** en VPS ampliada o **Minikube** en local) como adaptador opcional de aprendizaje detrás del puerto `AgentRunner`.

---

## 7. Consenso Arquitectónico en Software Factories (*OpenAI Symphony*, *OpenHands*, *GiTF*)

La revisión de orchestrators open-source actuales (*OpenAI Symphony / OpenSymphony*, *OpenHands*, *OpenCode `run` vs `serve`*, *GiTF*, *Multica*) confirma que una Software Factory reutilizable **no** debe acoplar su motor al formato CLI síncrono tradicional:

1. **Core Engine / Queue-First + Modo Dual (`CLI Thin Client` + `24/7 Worker Daemon`)**:
   - Toda la lógica reside en un **núcleo/SDK Python puro (`compass_factory`)** gobernado por una cola persistente en SQLite WAL (`factory.db`).
   - El binario `factory` actúa como punto de entrada único con dos modos de operación:
     - **Modo *One-Shot* (Local / CI)**: `factory run`, `factory resume`, `factory config`, `factory status` consumen el motor directamente sin servidor previo.
     - **Modo *Daemon / Worker* 24/7 (VPS / Fase 2+)**: `factory worker` / `factory serve` mantiene un bucle de supervisión que consume la cola `QUEUED`, despierta tareas en `PAUSED_COOLDOWN` cuando vence su `retry_after` (`claim_next_runnable_task`), y comparte el mismo motor con Telegram, Webhooks de GitHub o servidores MCP.
   - Regla estricta: `cli.py` es un adaptador fino (*Thin Client*) sin lógica de negocio.

2. **La Trampa del *"Worktree State Bleed / Missing `.venv`"***:
   - `git worktree add` aísla los ficheros rastreados por Git, pero **no copia** directorios ignorados (`.venv/`, `node_modules/`, `.env`), y múltiples agentes corriendo tests simultáneamente contra recursos compartidos sufren colisiones.
   - **Mitigación desde Día 1**: incorporar `worktree_setup_cmd` en `factory.yaml` / `FactoryConfig` (por defecto `"N/A"`, p. ej. enlazar el `.venv` o ejecutar `uv sync`) para preparar el entorno aislado inmediatamente tras crear el worktree.
