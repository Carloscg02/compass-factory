"""Work in every state, for the browser tests and the rehearsals: chat_tasks.py DB REPO."""

import json
import sys
from pathlib import Path

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.backlog import BacklogService
from compass_factory.core.models import BacklogPriority, StepRunInput, TaskStatus

FAILED, ASKING = "task-00000000f1", "task-00000000a1"
DECISION = {
    "summary": "¿Cuánto tiempo guardamos los avisos leídos?",
    "options": [
        "Siete días (ocupa menos)",
        "Treinta días (se puede volver a mirar)",
        "Siempre (la base crece sin límite)",
    ],
    "affected_adrs": [],
}
CHECK_ERROR = """Command `pytest -q tests/test_avisos.py` failed (exit_code=1)
E   sqlite3.OperationalError: no such column: avisos.leido
FAILED tests/test_avisos.py::test_marca_como_leido"""


def seed(db: Path, repo: Path) -> None:
    store = SqliteTaskStore(db)
    store.initialize()

    def task(task_id: str, title: str, stage: str = "spec", brief: str | None = None) -> None:
        store.create_task(task_id, str(repo), title, stage, context_brief=brief)
        store.transition_task(task_id, TaskStatus.RUNNING)

    task("task-00000000c1", "Exportar informes en PDF")
    url = "https://github.com/example/demo/pull/41"
    store.transition_task("task-00000000c1", TaskStatus.COMPLETED, "deliver", pr_url=url)
    task(FAILED, "Marcar avisos como leídos", "check", "Los avisos leídos no deben volver a salir.")
    built = "Añade el campo leido al modelo y a la API. Falta la migración."
    store.record_step_run(FAILED, StepRunInput("implement", role="builder", summary=built))
    store.record_step_run(
        FAILED, StepRunInput("check", exit_code=1, status="failed", error=CHECK_ERROR)
    )
    store.transition_task(FAILED, TaskStatus.FAILED, "check", CHECK_ERROR)
    task(ASKING, "Limpieza de avisos antiguos")
    decision = json.dumps(DECISION, ensure_ascii=False)
    store.transition_task(
        ASKING, TaskStatus.AWAITING_APPROVAL, "spec", pending_decision_json=decision
    )
    task("task-00000000d1", "Buscador de clientes", "implement")
    store.create_task("task-00000000e1", str(repo), "Modo oscuro en los correos")

    backlog = BacklogService(store=store)
    for title, priority, details in [
        ("Copia de seguridad diaria", "P0", "**Requiere** Exportar informes en PDF. Más."),
        ("Avisar por correo al cliente", "P1", "**Requiere** Marcar avisos como leídos. Más."),
        ("Traducir la portada", "P3", ""),
    ]:
        backlog.create_item(
            repo_alias="demo",
            repo_path=repo,
            title=title,
            priority=BacklogPriority(priority),
            details_md=details,
        )


if __name__ == "__main__":
    seed(Path(sys.argv[1]), Path(sys.argv[2]))
