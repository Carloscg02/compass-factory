# Relevo de compass-factory

- 12 de diciembre de 2026. Specs 21 y 22 integradas en `master` junto con Discovery de `2256021`. [Situación, límites y siguientes pasos](../EVALS-Y-ENTREGA.md).
- Primera activación de producción verificada con [Actions sobre cb5dca7](https://github.com/Carloscg02/compass-factory/actions/runs/49012094339). El VPS toma el último master aprobado, con respaldo y rollback. Comparar `/revision.txt` con origin y revisar el diario según el [manual](../../deploy/README.md). El laboratorio temporal se retiró.
- [Evals SDD y ODD](modules/deterministic-acceptance.md) en observación solo para compass-factory. `queue-dependencies` pasó tres veces en Docker en producción. Aún falta medir tareas reales, calibrar falsos resultados y acordar cuándo exigir cada escenario.
- Próximo trabajo recomendado en evals. Añadir comprobaciones de PWA y entrega en entornos desechables. Hacer explícita la cobertura por criterio en Discovery y conservar auditorías independientes.
- `task-e5c1b3b7a6` queda FAILED como historial. Su código se recuperó y la entrega se terminó por separado. [Contexto operativo](modules/operational-context.md) y [recuperación de FAILED](backlog.md) siguen pendientes.
- [Codex en el VPS y límites de persistencia](modules/worktree-and-agent-runners.md#codex-en-el-vps). Specs 18–20 desplegadas.
