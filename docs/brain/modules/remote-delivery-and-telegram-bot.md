# Módulo Vertical: `remote-delivery-and-telegram-bot` (`Spec 05`)

> **Spec de referencia**: [`specs/05-remote-delivery-and-telegram-bot/spec.md`](../../../specs/05-remote-delivery-and-telegram-bot/spec.md)  
> **Estado**: Implementado, verificado (`127 passed` totales) y auditado (`VERDICT: APPROVED`).

---

## Publicación del candidato · [Spec 69](../../../specs/69-publicacion-pr/spec.md)

En `core/orchestrator.py`, cada ruta decide si procede publicar y con qué permiso. El método común `_deliver_pr` llama al puerto, contrasta la URL recibida con el remoto verificado cuando lo hay y solo entonces registra el éxito. Es una comprobación de la **respuesta**. El adaptador conserva sus propios controles previos a fusionar. Rechazar una URL no deshace efectos que ya se hayan producido en GitHub.

| Entrada | Si la URL devuelta apunta a otro repositorio o resulta ilegible con remoto verificado |
|---|---|
| Puerta de riesgo que intenta publicar el borrador | Avisa del fallo y deja la tarea pendiente de aprobación. |
| Aprobación humana | Rechaza con 409 y conserva la PR anterior. Un fallo ordinario de publicación queda registrado como fallo de entrega. |
| Finalización | Registra el fallo y marca la tarea como fallida. |

En [las pruebas de la 69](../../../tests/test_candidate_pr.py) el puerto simulado devuelve una URL válida, una ajena o una ilegible. Comprueba los permisos, la URL conservada y la traza de cada intento. Para repetirlo, ejecuta `.venv/bin/python -m pytest -q tests/test_candidate_pr.py` desde la raíz. No requiere publicar en GitHub.

## Entrega protegida · [Spec 32](../../../specs/32-aprobacion-humana-automejoras/spec.md)

Esta política prevalece sobre las opciones generales de entrega descritas en la Spec 05. Configurar `governance` solo en el YAML global del operador. Registrar los dos remotos reales normalizados (host, organización y nombre) y comprobarlos de nuevo si se renombran los repositorios. El siguiente ejemplo usa nombres ficticios.

```yaml
governance:
  protected_repos:
    - github.com/organizacion/compass-factory
    - github.com/organizacion/compass-harness
  protected_surfaces:
    - infra/permisos/
  require_verified_repo_identity: true
```

- El núcleo combina esta lista con los marcadores de paquete, el repositorio de ejecución y las rutas de gobernanza predeterminadas. Un solo archivo protegido afecta a toda la PR. Si la identidad es incierta, comprobar remoto de lectura y escritura, worktree y PR antes de regenerar la evidencia.
- La base se conserva como SHA. Una tarea antigua con base simbólica y entrega remota requiere recuperar su base original. No sustituirla por el HEAD posterior a la implementación.
- Comprobar PR, SHA y evidencia en kband o `factory status <id> --json`. Para fusionar usar la acción expresa en la tarjeta, el botón de Telegram ligado a la revisión o `factory approve <id> --merge --revision <sha-completo>` en una cuenta de operador. El parámetro opcional `--approved-by` comprueba la cuenta efectiva. La API y la PWA pueden enviar `expected_revision` y `expected_pr_url`. Las aprobaciones intermedias y «Solo aprobar» dejan la fusión sin autorizar.
- Si cambia la revisión, recuperar la evidencia vigente y revisar de nuevo. GitHub verifica la cabecera de la PR y recibe `--match-head-commit` sin programar una fusión futura. Los checks pendientes requieren volver a comprobar el estado de la PR.
- El filtrado de entorno y montajes reduce la exposición de credenciales. Mantener el acceso a la cuenta de operador, al servicio web, al chat autorizado y a los secretos de entrega fuera del alcance del candidato. Una etiqueta de actor no autentica por sí sola a una persona. Usar aislamiento de procesos y cuentas para ejecutar código ajeno.


## 1. Capacidad Funcional
Entrega remota segura en GitHub (`git push` sin `--force` restringido a ramas `factory/*` + `gh pr create` / `gh pr ready` / `gh pr merge` bajo política `auto_merge_low_risk`) y control bidireccional por Telegram Bot API con cero dependencias externas nuevas (`urllib` + Long Polling), operando en dos procesos desacoplados sobre el mismo `factory.db` SQLite WAL: `factory worker --telegram-notify` (alertas push con botones inline y enlace `pr_url`) y `factory telegram` (gobernanza remota con whitelist `allowed_chat_ids` *fail-closed*).

---

## 2. Corte Vertical (Dominio → Puertos → Adaptadores → CLI)

1. **Dominio puro (`src/compass_factory/core/`)**:
   - [`models.py`](../../../src/compass_factory/core/models.py): añade `DeliveryConfig`, `TelegramConfig`, `PrDeliveryResult`, `TelegramInlineButton`, `TelegramUpdate`, `TelegramPollSummary`, los campos `delivery` y `telegram` en `FactoryConfig`, y `pr_url: str | None = None` en `TaskRecord` y `NotificationEvent`.
   - [`orchestrator.py`](../../../src/compass_factory/core/orchestrator.py): integra `pr_delivery: PrDeliveryPort | None` para crear Draft PR en `HIGH_RISK` (preservando `AWAITING_APPROVAL` ante fallo), promocionar/crear PR listo en `approve_task` final (sin auto-merge en `HIGH_RISK` y manteniendo `AWAITING_APPROVAL` si falla), y crear/auto-mergear PR en `LOW_RISK` (`_finalize_completed`, transicionando a `FAILED` ante fallo), propagando `pr_url` a `TaskRecord` y `NotificationEvent`.
   - [`telegram_bot.py`](../../../src/compass_factory/core/telegram_bot.py): `TelegramBotService` con política *fail-closed* sobre `allowed_chat_ids`, comandos `/start`, `/help`, `/status`, `/logs`, `/run` (restringido a `repo_aliases`/`default_repo`), `/approve`, `/feedback`, `/cancel`, `/abort`, callbacks inline (`approve:`, `cancel:`, flujo de dos pasos `feedback:`), `poll_once` y `run_loop`.
2. **Puertos (`src/compass_factory/ports/`)**:
   - [`pr_delivery.py`](../../../src/compass_factory/ports/pr_delivery.py): `PrDeliveryPort` (`Protocol`) y `PrDeliveryError`.
   - [`telegram.py`](../../../src/compass_factory/ports/telegram.py): `TelegramClientPort` (`Protocol`) y `TelegramApiError`.
   - [`task_store.py`](../../../src/compass_factory/ports/task_store.py): parámetro opcional `pr_url` en `transition_task` y `update_task_progress`.
3. **Adaptadores (`src/compass_factory/adapters/`)**:
   - [`config_loader.py`](../../../src/compass_factory/adapters/config_loader.py): carga en cascada de `delivery` y `telegram` con validación de `merge_method` y `allowed_chat_ids`.
   - [`sqlite_store.py`](../../../src/compass_factory/adapters/sqlite_store.py): columna `pr_url TEXT` con migración idempotente vía `PRAGMA table_info(tasks)`.
   - [`gh_pr_delivery.py`](../../../src/compass_factory/adapters/gh_pr_delivery.py): `GhPrDelivery` sobre `git`/`gh` con guardarraíl `factory/*`, prohibición de `--force`/`-f` y auto-merge únicamente con `auto_merge=True` y `draft=False`.
   - [`telegram_client.py`](../../../src/compass_factory/adapters/telegram_client.py): `UrllibTelegramClient` basado exclusivamente en `urllib`/`json` con sanitización `<redacted>` del token en excepciones.
   - [`notifiers.py`](../../../src/compass_factory/adapters/notifiers.py): `CompositeNotifier` (aislamiento de fallos por destino) y `TelegramNotifier` (botones inline en `task_awaiting_approval` y enlace `pr_url`).
4. **Adaptador de entrada CLI (`src/compass_factory/cli.py`)**:
   - [`cli.py`](../../../src/compass_factory/cli.py): añade `pr_url` al detalle de tarea, `--pr` en `factory run`, cableado de `GhPrDelivery` en `run`/`approve`/`worker`, `--telegram-notify` en `factory worker` y el nuevo subcomando `factory telegram` con validación *fail-closed* y parada elegante (`SIGINT`/`SIGTERM`).

---

## 3. Suite de Pruebas (`tests/`)
- `tests/test_pr_delivery_and_config.py` (cascada `delivery`/`telegram`, migración SQLite `pr_url` y guardarrailes de `GhPrDelivery`).
- `tests/test_orchestrator_pr_delivery.py` (Draft PR en `HIGH_RISK`, `approve_task` ready/retry, `LOW_RISK` con/sin `auto_merge_low_risk` y propagación de `pr_url`).
- `tests/test_telegram_client_and_notifiers.py` (`UrllibTelegramClient` contra `ThreadingHTTPServer` real, redacción de token, `TelegramNotifier` y `CompositeNotifier`).
- `tests/test_telegram_bot_and_cli.py` (`TelegramBotService` fail-closed, comandos, callbacks y feedback interactivo, más CLI `factory run --pr`, `factory worker --telegram-notify` y `factory telegram --once --json`).
