# Módulo Vertical: `worktree-and-agent-runners` (`Spec 02`)

> **Spec de referencia**: [`specs/02-worktree-and-agent-runners/spec.md`](../../../specs/02-worktree-and-agent-runners/spec.md)  
> **Estado**: Implementado, verificado (`69 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## 1. Capacidad Funcional
Capa de aislamiento de repositorios en disco (`git worktree` con rama `factory/<task-id>` y hook `worktree_setup_cmd` con rollback atómico) y capa de ejecución headless agnóstica por rol (`AgentRunnerPort`, `RunnerRegistry`, detección determinista de `COOLDOWN`/`429`, timeouts con limpieza de grupo de procesos `os.killpg` y los adaptadores reales `AgyCliRunner` y `OpenCodeCliRunner`).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `WorktreeInfo`, `RunStatus` (`SUCCESS`, `ERROR`, `TIMEOUT`, `COOLDOWN`), `RunRequest` y `RunResult`.
   - [`registry.py`](../../../src/compass_factory/core/registry.py): `RunnerRegistry`, `UnknownRoleError` y `UnknownRunnerError` resolviendo `Role -> (AgentRunnerPort, model)` sin acoplamiento a proveedores concretos.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`worktree_manager.py`](../../../src/compass_factory/ports/worktree_manager.py): `WorktreeManagerPort` (`Protocol`).
   - [`agent_runner.py`](../../../src/compass_factory/ports/agent_runner.py): `AgentRunnerPort` (`Protocol`).
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`git_worktree.py`](../../../src/compass_factory/adapters/git_worktree.py): `GitWorktreeManager`, `WorktreeError`, `WorktreeSetupError`. Sanitiza `task_id`, crea worktrees aislados en `factory/<task_id>`, ejecuta `worktree_setup_cmd` en `cwd=worktree_path` con rollback atómico en fallo/timeout, parsea `git worktree list --porcelain` (exponiendo el SHA `HEAD` en `base_ref`) y limpia worktrees/ramas.
   - [`runner_common.py`](../../../src/compass_factory/adapters/runner_common.py): `execute_subprocess` (`Popen` con `stdin=DEVNULL`, `start_new_session=True` y `os.killpg(..., SIGKILL)` en `TimeoutExpired`), `detect_cooldown` (`429`, `RESOURCE_EXHAUSTED`, `quota exceeded`, `window exhausted` + parseo de `Retry-After` en `s`/`m`/`h`). Solo lee stderr, las líneas sueltas y los eventos de error explícitos: lo que el agente lee o escribe en su transcripción no es un límite, y un corte por tiempo queda como `TIMEOUT`. También `run_cli_command`.
   - [`agy_runner.py`](../../../src/compass_factory/adapters/agy_runner.py): `AgyCliRunner` (`--print-timeout <sec>s`, `--dangerously-skip-permissions` en escritura, `--sandbox` en `read_only=True`, omisión de `--model` en `"default"`, detección `status == "ERROR"` y extracción de `usage.cache_read_tokens` + `cost_usd`). En lectura usa `--sandbox` solo fuera de Docker. Dentro, ese aislamiento no puede arrancar y agy cancelaba el turno al pedir permiso, así que Factory se apoya en el proyecto montado sin escritura (`RunRequest.write_protected`). La red y la sesión de agy, montada con escritura, siguen a su alcance, igual que al construir. Ningún otro montaje con escritura debe contener los repositorios.
   - [`opencode_runner.py`](../../../src/compass_factory/adapters/opencode_runner.py): `OpenCodeCliRunner` (`opencode run --format json`, `--auto` solo en escritura, omisión de `-m` en `"default"`, parseo NDJSON de eventos `text`/`part.text` y `step_finish`/`part.tokens.{input,output,cache.read}` + `part.cost`).
    - [`runner_factory.py`](../../../src/compass_factory/adapters/runner_factory.py): `build_default_runner_registry()` registrando `"agy"`, `"claude"`, `"codex"` y `"opencode"`, con subclases que añaden la [comprobación previa](#comprobación-previa-de-agentes).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_git_worktree.py` (aislamiento sobre repos Git reales en `tmp_path`, `worktree_setup_cmd`, rollback en fallo/timeout, `list_worktrees` y `remove_worktree`).
- `tests/test_runner_registry.py` (`RunnerRegistry`, `detect_cooldown` y `execute_subprocess`).
- `tests/test_agy_runner.py` (`AgyCliRunner` con scripts stub ejecutables reales en `tmp_path`).
- `tests/test_opencode_runner.py` (`OpenCodeCliRunner` con stream NDJSON, ruido no-JSON y `build_default_runner_registry` contra `factory.example.yaml`).
- `tests/test_agent_preflight.py` (comprobación previa con ejecutables simulados: disponible, ausente, roto, sin Docker, compatibilidad con runners sin `check_available` y etapas omitidas por falta de cerebro).

## Comprobación previa de agentes

Antes de crear la copia de trabajo, Factory comprueba que los agentes de las etapas pendientes pueden arrancar. Antes, una tarea con un ejecutable ausente o un daemon de Docker caído gastaba un turno en fallar.

- **Puerto opcional** ([`agent_runner.py`](../../../src/compass_factory/ports/agent_runner.py)): `AgentAvailability(available, reason)` y `AgentPreflightPort.check_available(workspace_dir)`. Un runner sin `check_available` sigue siendo válido y se considera disponible.
- **Adaptadores** ([`runner_factory.py`](../../../src/compass_factory/adapters/runner_factory.py)): `build_default_runner_registry` devuelve subclases finas de cada runner que ejecutan `<binario> --version` con un tope de 10 s. Con Docker activo, el envoltorio consulta además el daemon y arranca el agente en un contenedor. Ver [Docker](docker-agent-runner.md#comprobación-previa-del-entorno-docker).
- **Orquestador** ([`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py)): `_check_agent_availability` reúne los roles de las etapas de agente desde la actual y comprueba cada runner una sola vez. Las etapas que se van a omitir por falta de cerebro no cuentan. Una etapa sin rol, o con un rol que no está en la configuración, bloquea la tarea con el motivo. Un agente no disponible termina la tarea como `FAILED` con «No se puede iniciar la tarea: …», sin copia de trabajo.

Ninguna de estas comprobaciones envía un prompt ni consume llamadas al modelo. Demuestran que el ejecutable arranca, no que la cuenta esté autorizada ni que el modelo responda. Solo se comprueba el rol principal de cada etapa: el refutador opcional (`refuter_role`) queda sin comprobar si usa otro agente.

## Spec 18 · Codex en kband
`model_catalog.codex` alimenta `/api/meta`, Fábrica y LaunchConfigFields (Backlog y Discovery). El selector por rol transmite el modelo a RunRequest. CodexCliRunner usa exec efímero, omite -m para default y conserva el último mensaje del agente. Una reconexión recuperada no borra errores permanentes. DockerAgentRunner admite `runner` por montaje, excluido del verificador cuando se especifica. Ver [despliegue ARM64](../../DEPLOYMENT.md#codex-en-docker-arm64) y las pruebas test_claude_and_codex_runners, test_docker_agent_runner, test_web_api_auth_and_rest y backlog.spec.ts.

## Spec 19 · Razonamiento por rol
En Fábrica, Backlog y Discovery, elegir Codex activa el selector de razonamiento. Automático deja el modelo sin sufijo. Ligero, Medio, Alto y Muy alto añaden respectivamente `@low`, `@medium`, `@high` y `@xhigh` al identificador persistido. Solo CodexCliRunner lo descompone en modelo y configuración de ejecución, también para `default@low`. El catálogo sigue conteniendo modelos base. Pruebas en PresetPanel, LaunchSheet, factory.spec.ts, backlog.spec.ts, test_web_api_auth_and_rest y test_claude_and_codex_runners.

## Codex en el VPS

### Evidencia del 12 de diciembre de 2026

- En ARM64, el primer intento con el binario suelto devolvió `OK` sin crear el archivo. Faltaba `codex-code-mode-host`. La prueba fiable comprueba el contenido desde fuera del contenedor.
- Con el paquete completo 0.177.1, [Docker rootless](docker-agent-runner.md#spec-20--codex-en-docker-rootless) y `gpt-6-luna@low`, el runner creó `proof.txt` con `KBAND_OK` en un Git temporal. La prueba se hizo antes de activar la configuración verificada. Se contrastaron los archivos desplegados y la configuración de producción. [Prueba observada](../../../specs/20-rootless-codex/tasks.md).
- Playwright comprobó selección y envío con API simulada en móvil y escritorio. La API y la PWA de producción se comprobaron por separado. Quedan sin validar un ciclo SDD completo iniciado desde un teléfono y la ejecución real de los demás modelos.
- Suites finales de las specs 18–20. Pytest 446 aprobadas, Vitest 47, Playwright 65 y una omitida. Ruff, TypeScript, ESLint, tokens y build correctos.

### Autenticación persistente

El usuario del worker completó el inicio de sesión por dispositivo. El código enviado por correo verifica la identidad. El código mostrado en el terminal vincula el dispositivo. La sesión reside en el directorio privado `~/.codex` del usuario del servicio y se monta con escritura solo para Codex. Un contenedor nuevo y la comprobación tras reiniciar los servicios devolvieron `Logged in using ChatGPT`.

**Por comprobar a largo plazo.** Falta observar la renovación al vencer el acceso y la reutilización después de reiniciar la máquina. Un estado de sesión local positivo no garantiza que la siguiente solicitud remota vaya a funcionar. En el siguiente uso normal, registrar fecha y resultado de una operación real. No cerrar sesión para ensayar la renovación.

Si falla una tarea, comprobar primero `codex login status` con el usuario del worker y en un contenedor nuevo con los mismos montajes. Si difieren, revisar HOME, ruta y permisos de escritura antes de repetir la autorización. Si coinciden, distinguir un fallo de autenticación de un error del modelo, cuota o ejecución de herramientas. Consultar el [procedimiento de despliegue](../../DEPLOYMENT.md#codex-en-docker-arm64). No registrar códigos ni credenciales.

## Modelos Helium en `agy`
`model_catalog.agy` incluye los 4 identificadores literales expuestos por `agy models` (`gemini-helium-low`, `gemini-helium-medium`, `gemini-helium-high`, `gemini-helium-xhigh`), sin sufijo `@effort` (a diferencia de `codex`). Alimentan `/api/meta`, **Fábrica**, **Backlog**, **Discovery**, **Reintentar**, `factory models` y Telegram `/models`. Verificado en el VPS ARM64 con `agy 1.5.25` dentro de Docker rootless (`compass-factory-runner:latest`).

## Continuar una conversación

`RunRequest.session_id` pide continuar y `RunResult.session_id` devuelve la conversación del turno. OpenCode usa `--session` y Antigravity `--conversation`. Ambos guardan las conversaciones en el directorio del host que montan los contenedores. Un agente sin esta función ignora el campo y empieza de nuevo. `call_budget.py` repite el turno sin conversación solo si el agente dice que no existe. Cualquier otro fallo pudo cambiar el proyecto. Antigravity parece informar de los tokens acumulados de toda la conversación, así que sus correcciones pueden contar de más, también para `max_task_tokens` si se configura.

El constructor necesita las dependencias de las pruebas. En la VPS, `docker.image` usa la imagen de Verify.
