# Spec 91 · Integración nativa T3 Code ↔ kband (`BotLevel.DIRECT` / «Dirigir» en `/mcp`)

## Objetivo
Promover el contrato validado del prototipo `t3_bridge` como nivel nativo `BotLevel.DIRECT` («Dirigir») dentro del único servidor `/mcp` de `kband`, manteniendo intacto Spec 63 (`read`, `propose`, `launch`) para bots externos como Muse o Grok.

## Restricciones de aislamiento
- No modificar `src/compass_factory/core/orchestrator.py`, `discovery.py`, `verification.py`, `retry.py` ni runners.
- Respetar estrictamente la regla hexagonal `TID251` (`core/` nunca importa de `adapters/`).
- No introducir ningún proceso puente separado: todo corre sobre el servidor `/mcp` único (`McpDoor`).

## Criterios de Aceptación (CA)

| ID | Criterio | Verificación |
|---|---|---|
| CA-1 | **Compatibilidad total de Spec 63:** Las claves `read`/`propose`/`launch` siguen viendo únicamente las 6 herramientas de Spec 63 en `/mcp` y nunca ven ni pueden invocar herramientas de operador ni `ui://kband/status` (cualquier intento se rechaza y se registra en `bot_calls`). | `existing-test` + `new-seam-test` |
| CA-2 | **Nivel `BotLevel.DIRECT` y catálogo de operador en `/mcp`:** Una clave con al menos un grant `direct` expone en `/mcp` las 18 herramientas de operador (`factory_status`, `list_projects`, `list_backlog`, `create_backlog_item`, `update_backlog_item`, `list_proposals`, `settle_proposal`, `launch_item`, `list_tasks`, `get_task_detail`, `get_task_diff`, `cancel_task`, `request_changes`, `retry_task`, `prepare_approval`, `confirm_approval`, `prepare_decision`, `confirm_decision`), respetando el alcance por proyecto de sus `grants`. | `new-seam-test` |
| CA-3 | **Cierre de fichas locales vía `update_backlog_item`:** `update_backlog_item` permite actualizar título, resumen, detalles, prioridad y `status` (`OPEN`, `IN_DISCOVERY`, `QUEUED`, `DONE`, `ARCHIVED`), permitiendo cerrar como `DONE` fichas trabajadas en local desde T3. | `new-seam-test` |
| CA-4 | **HITL híbrido gobernado por `kband`:** `prepare_approval` y `prepare_decision` emiten tickets de un solo uso ligados a `(bot_id, action, task_id, stage, expected_revision, expected_pr_url, merge, risk_level)` con TTL y bloqueo tras 3 intentos fallidos. En modo `hybrid` (por defecto), solo `merge=True` o `risk_level="high_risk"` omiten `confirm_code` y lo envían fuera de banda vía `NotifierPort` (Telegram/notificador); el resto devuelve `confirm_code` inline. Si falta canal fuera de banda (o falla el envío) cuando es obligatorio, falla cerrado. | `new-seam-test` |
| CA-5 | **Gobernanza de fusión para operador MCP:** `core/merge_governance.py` acepta el actor `mcp:operator+hitl` y rechaza cualquier otro actor `mcp:*`. `confirm_approval` con `merge=True` exige verificación `out_of_band` efectiva antes de invocar `approve_task(..., approved_by="mcp:operator+hitl")`. | `new-seam-test` |
| CA-6 | **Recurso visual ligero `ui://kband/status`:** `factory_status` incluye `_meta: {"ui": {"resourceUri": "ui://kband/status"}}` y el recurso `ui://kband/status` devuelve HTML escapado (protegido contra XSS), `mime_type="text/html;profile=mcp-app"` y token `--muted-foreground`. | `new-seam-test` |
| CA-7 | **API y UI para conceder/revocar `direct`:** `/api/bots` acepta y persiste `level="direct"` por proyecto; `web/src/features/factory/BotsPanel.tsx` añade la opción «Dirigir» con texto explicativo claro, oculta los topes diarios cuando el nivel es `direct`, actualiza el aviso al pie si algún grant es `direct`, cumple tokens (`check:tokens`) y pasa tests de frontend. | `new-seam-test` + `visual-check` |
| CA-8 | **Regla hexagonal `TID251` intacta:** `ruff check` y `tests/test_architecture_lint.py` pasan sin excepciones. | `existing-test` |

## Registro de Cobertura Pendiente
- Ningún criterio queda en `manual-only`. La comprobación del render nativo del recurso `ui://kband/status` dentro de la UI de T3 Code y la recepción real de un código en Telegram de producción se validan tras el despliegue en VPS (el despacho a `NotifierPort` y formateo de `TelegramNotifier` sí quedan cubiertos con tests de seam).
