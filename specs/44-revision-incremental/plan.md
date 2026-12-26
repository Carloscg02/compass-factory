# Plan · 44

1. `core/incremental_review.py`. Decide si la revisión es completa o por cambio, busca los archivos afectados y comprueba si una auditoría sigue cubriendo el candidato. Sin entrada ni salida.
2. `adapters/git_worktree.py` y su puerto. `snapshot_tree` guarda el candidato como árbol de Git con un índice temporal. `tree_delta` compara dos árboles y aparta lo que llega tal cual de la rama principal.
3. `core/orchestrator.py`. Aplica el plan al auditar, guarda el alcance en el informe y comprueba la vigencia antes de la puerta de riesgo, tras sincronizar, al entregar y al aprobar. Los cuatro puntos lanzan el mismo aviso interno (`_ReviewOutdated`). `run_task` decide si repite la auditoría o detiene la tarea.
4. `core/review_breaker.py`. Recupera el fallo del check cuya corrección se interrumpió.
5. `evals/factory-bench/cases/incremental-review`. Compara con el flujo anterior.

Parte del borrador `755658f`, adaptado al contrato confirmado de la 3.3 (spec 43).

El alcance va dentro de `audit_reports.report_json`, sin migración. Sin dependencias nuevas ni cambios de interfaz.
