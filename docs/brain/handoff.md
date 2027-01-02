# Relevo de kband · 1 de enero de 2027

[Rumbo y prioridades](ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases) · [Backlog](backlog.md) · [Historial](historial-hasta-80.md)

## Para retomarla

La referencia es la [pirámide de Lauren Tan, de SpaceX](ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases). Harness ayuda a que el proyecto exprese sus reglas y Factory las ejecuta, comunica y verifica. Seguimos en B, análisis estático durante la edición.

- **4.2 acordada, sin activar.** La ficha `bl-6d1963eb04` de la VPS y el [backlog local](backlog.md) recogen el [diseño de automejora](ejecucion-bloques-3-4.md#cómo-descubrir-oportunidades-de-mejora-42). Comprobar que la importación mantiene la clave `incidentes-regresiones-reincidencia` sin conflictos.
- **Spec 90 integrada sobre `87b784c`.** El [lector del plan](modules/criteria-contract.md#del-plan-a-verify) incorpora `parse_planned_criteria`, encabezados numerados (`### 4. Criteria Verification Contract`) y `target_literal`, recuperando los criterios reales sin duplicarlos. [Verificación y límites](../../specs/90-criterios-verificables/tasks.md#cierre-local).
- **Spec 92 integrada sobre `c9109f9`.** UX de revisión de entrega y aprobación: resumen real desde `consolidate` y limpieza lineal de etiquetas internas, enlace seguro a PR, `DeliverySummary` con guardas de vigencia, `AUDIT_V1` legible, colapso del ruido y reintentos del Hilo, capturas primero y `test_tampering` agrupado en Evidencias/Aprobación, notas en Markdown seguro, `DiffTab` agrupado y corrección del falso timeout en `base_red.py`. Auditoría independiente (`gemini-4-neon`, `high`) **APPROVED** tras ronda 2 (`80f55cd`). En curso aparte la auditoría en solo lectura (Helium High) sobre por qué faltaron pruebas visuales en el arnés/Factory al proponerla. [Spec](../../specs/92-ux-revision-entrega/spec.md) · [Tareas](../../specs/92-ux-revision-entrega/tasks.md).
- **Límite único entregado.** `task-16cc6f28ec` quedó COMPLETED: 10 llamadas por tarea por defecto, ajuste en la web; sin límite mensual ni bolsa de experimentos; Discovery no descuenta de la tarea; pausa unificada por llamadas y revisión; «Continuar con 5 más» idempotente y solo para persona operadora; compatibilidad con configuración y tareas anteriores. Verify: 6/6 PASS. [Detalle](modules/call-budget.md).
- **Cerrado.** `task-45169902be` quedó COMPLETED. Gemini aprobó la integración (376) y Carlos fusionó la PR 9. Despliegue de entonces en `75e76d1`. Falta observar la comprobación de arranque con agentes reales. No cubre el refutador opcional si usa otro agente.
- **Regla hexagonal entregada.** `task-e9a5dff46f` quedó COMPLETED. `pyproject.toml` activa `TID251` y prohíbe `compass_factory.adapters` en `src/compass_factory/core/**`, con mensaje que remite a `compass_factory.ports`; puertos, adaptadores y tests conservan el permiso. `tests/test_architecture_lint.py` prueba rechazo, corrección y reglas previas. Verify: 6/6 PASS (pytest, ruff, web test/static/e2e y `compass check`). [Detalle](modules/early-feedback.md#regla-hexagonal-en-factory).
- **Resultado del piloto previo.** Ruff general se ejecutó durante la edición y en los cinco Verify. Antes de este cambio la regla hexagonal no estaba configurada. [Registros y ensayo aislado](modules/early-feedback.md#primer-encargo-real) con OpenCode real y modelo simulado.
- **Para una revisión posterior.** El Hilo mezcló fallos antiguos con el estado final. La comparación con la base inicial contó 39 archivos frente a 10 en la PR e incluyó 24 alertas de alcance ya presentes en master. Hubo avisos de manipulación sobre pruebas ajenas al cambio. Los criterios figuraron caducados y solo se guardó el parche. Separar evidencia vigente, incidencias históricas y riesgos reales. Para este backend interesa demostrar el arranque y el fallo sin consumo.

## Operación y cola

- Carlos aprueba cada fusión y despliegue de Factory y Harness. Subir a master despliega. No reiniciar servicios ni publicar con tareas activas o en cola. No relanzar ni cambiar configuración sin permiso.
- Siguen en la PWA `bl-b1fde58679` (2 CPU), `bl-a029e2aadd` (entornos) y `bl-6d99584dff` (informe).
- VPS con imagen `compass-factory-verify:latest`, constructor OpenCode con DeepSeek y revisor Gemini con Antigravity. Claude sin preparar por decisión de Carlos. Tope único de 10 llamadas por tarea, configurable en la web. Ruff temprano solo en Factory.
- [Renovar la credencial de GitHub](../../deploy/README.md) antes del 30 de enero de 2027. Conservar copias de configuración y la imagen `9b7b3a2fc2f5` hasta autorización.
- Conservar árboles y registros de `task-ed2d6e15dd` y `task-a482b61388` sin relanzar ni registrar resolución. Sin autorizar el aviso de truncado de la nota de reintento, C y D.
