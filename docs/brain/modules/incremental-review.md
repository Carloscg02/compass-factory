# Revisión por cambio y auditoría final

`core/incremental_review.py` decide qué cubre cada auditoría. [Spec 44](../../../specs/44-revision-incremental/spec.md).

- **Registro.** Antes de auditar, `snapshot_tree` guarda el candidato como árbol de Git. El informe lleva `scope` con modo, árbol, huella de entradas, archivos y líneas.
- **Por cambio.** Tras un rechazo, el Auditor recibe el diff desde lo rechazado, los archivos que nombran lo cambiado y los hallazgos pendientes.
- **Completa.** Se usa si cambian las entradas, el alcance, un verificador o una dependencia, si hay plan o instrucciones nuevas, si lo corregido se usa en más de 12 archivos, y siempre en alto riesgo o automejora.
- **Vigencia.** `uncovered` explica por qué una auditoría ya no vale. Se comprueba antes de la puerta de riesgo, tras sincronizar con la rama principal, al entregar y al aprobar. Lo que llega tal cual de la rama principal se aparta con la revisión que el candidato ya incorpora. `_main_base` la lee del último paso `git_sync` correcto (`main=<sha>`), que se anota también si un agente ya la había fusionado, así que sobrevive a un reinicio y no depende de referencias que un agente pueda mover. `tree_delta` compara cada árbol con su propia base (`scope["base"]`), así que perder un cambio propio no pasa por algo ajeno. `_needs_full_audit` suma al riesgo los archivos de la última auditoría. Los `.md` de `docs/` no la invalidan, salvo `architecture.md`.
- **Repetición.** `_ReviewOutdated` lo resuelve `run_task`. Un paso `final_audit` con estado `requested` devuelve el candidato a los checks y a la auditoría, y después va directo a la puerta. Ocurre una vez por construcción. La siguiente anota `stopped` y deja la tarea en `FAILED`, recuperable desde la auditoría. Al aprobar, la petición recibe 409 (`review_outdated`) y la tarea vuelve a la cola en esa etapa.
- **Fusión automática.** Exige una revisión vigente, aunque sea por cambio.

Los árboles de Git sin rama se limpian con el tiempo. Si falta el de la revisión anterior, la siguiente es completa.
