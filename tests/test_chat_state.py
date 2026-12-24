"""What the agent is told about the projects, and when (Spec 50, CA-1 to CA-8)."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import replace
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from support.chat import (
    FAST,
    ask,
    async_test,
    bodies,
    chat_world,
    idle,
    running_engine,
    until,
    wait_idle,
)

from compass_factory.adapters import chat_state
from compass_factory.adapters.sqlite_chat_store import SqliteChatStore
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    StepRunInput,
    TaskRecord,
    TaskStatus,
)
from compass_factory.core.project_state import MAX_STATE, project_state, task_state

API = "/api/chat"
AT = "2026-12-24T09:32:00+00:00"
MONTH = {"month_remaining": 12, "order_remaining": 3, "reason": None, "resume": "Sigue."}
DECISION = json.dumps(
    {
        "summary": "¿Qué cola usamos?",
        "options": ["Una (sencilla)", "Dos (rápida)"],
        "affected_adrs": [],
    }
)


def new_id() -> str:
    return uuid.uuid4().hex


def task(number: int, status: TaskStatus, **fields) -> TaskRecord:
    base = TaskRecord(
        f"task-{number:010x}",
        "/srv/demo",
        f"Tarea {number}",
        status,
        "check",
        *[None] * 5,
        *[0] * 4,
        AT,
        AT,
    )
    return replace(base, **fields)


def item(number: int, priority: str = "P2", **fields) -> BacklogItemRecord:
    base = BacklogItemRecord(
        f"bl-{number}",
        "demo",
        "/srv/demo",
        None,
        BacklogItemKind.FEATURE,
        f"Ficha {number}",
        "",
        "",
        BacklogPriority(priority),
        BacklogItemStatus.OPEN,
        number,
        None,
        None,
        None,
        AT,
        AT,
    )
    return replace(base, **fields)


def state(tasks=(), items=(), month=MONTH, **more) -> str:
    return project_state(tasks, items, month, lambda path: path.rsplit("/", 1)[-1], **more)


# -- the text ------------------------------------------------------------------------------------


def test_the_state_has_what_a_person_would_ask_about():
    text = state(
        [
            task(1, TaskStatus.AWAITING_APPROVAL, pending_decision_json=DECISION),
            task(2, TaskStatus.FAILED, error="Command `pytest` failed (exit_code=1)"),
            task(3, TaskStatus.RUNNING, current_stage="implement"),
            task(4, TaskStatus.QUEUED),
            task(5, TaskStatus.COMPLETED, pr_url="https://example.com/pr/7"),
            task(6, TaskStatus.PAUSED_COOLDOWN, retry_after=AT, error="cuota"),
            task(7, TaskStatus.AWAITING_APPROVAL, error="Toca el despliegue"),
        ],
        [
            item(1),
            item(2, "P0", details_md="Texto.\n\n**Requiere** 3.2b, Ficha 1 y Spec 31. **Entrada**"),
            item(6, title="3.2b · Hallazgos", status=BacklogItemStatus.DONE),
            item(3, status=BacklogItemStatus.DONE),
            item(4, kind=BacklogItemKind.PHASE),
            item(5, "P1", status=BacklogItemStatus.IN_DISCOVERY),
        ],
        zone=ZoneInfo("Europe/Madrid"),
    )
    assert "Esperan tu decisión: 2" in text
    for expected in (
        "[Tarea 1](/tasks/task-0000000001) · demo · 24-12 10:32 · pregunta «¿Qué cola usamos?»"
        " Opciones: (1) Una (sencilla) (2) Dos (rápida)",
        "espera tu aprobación en la etapa check: «Toca el despliegue»",
        "se detuvo en check: «Command `pytest` failed (exit_code=1)»",
        "En curso: 2",
        "en la etapa implement",
        "en pausa hasta 24-12 10:32: «cuota»",
        "En cola: 1",
        "con PR: https://example.com/pr/7",
        "quedan 12 llamadas",
        "abiertas del backlog, por prioridad: 3",
        "P0 [Ficha 2](/backlog/bl-2) · demo · requiere: 3.2b (hecho), Ficha 1 (pendiente),"
        " Spec 31 (no consta si está hecho)",
        "[Ficha 5](/backlog/bl-5) · demo · se está hablando en Discovery",
    ):
        assert expected in text, expected
    assert text.index("[Ficha 2]") < text.index("[Ficha 5]") < text.index("[Ficha 1]")
    assert "Ficha 3" not in text and "Ficha 4" not in text


def test_nothing_is_presented_as_more_than_it_is():
    parked = task(1, TaskStatus.FAILED, parked_at=AT, parked_reason="sin prisa", error="roto")
    text = state([parked, task(2, TaskStatus.COMPLETED)], month=None)
    assert "Se detuvieron y esperan que alguien las mire: 0" in text
    assert "Apartadas a propósito: 1" in text and "sin prisa" in text
    assert "no significa fusionada ni desplegada" in text
    assert "sin PR anotado" in text
    assert "No se sabe cuántas llamadas" in text
    spent = {**MONTH, "month_remaining": 0, "reason": "Presupuesto agotado.", "resume": "Espere."}
    assert "no puede hacer ninguna llamada a agentes. Presupuesto agotado. Espere." in state(
        month=spent
    )
    broken = task(3, TaskStatus.AWAITING_APPROVAL, pending_decision_json="{")
    assert "no se puede leer" in state([broken])


def test_what_an_item_requires_is_looked_up_in_its_own_project():
    needs = "**Requiere** Copiar y pegar."
    others = [
        item(2, title="Copiar", repo_alias="otro", status=BacklogItemStatus.DONE),
        item(3, title="pegar", status=BacklogItemStatus.QUEUED),
    ]
    all_items = [item(1, details_md=needs), *others]
    assert "requiere: Copiar (no consta si está hecho), pegar (pendiente)" in state([], all_items)
    # A whole name wins over its pieces, and a finished task counts.
    done = task(1, TaskStatus.COMPLETED, title="Copiar y pegar")
    assert "requiere: Copiar y pegar (hecho)" in state([done], all_items)
    # Not that of another project. And once done, an attempt that failed changes nothing.
    away = replace(done, repo_path="/srv/otro")
    assert "Copiar (no consta" in state([away], all_items)
    failed = task(2, TaskStatus.FAILED, title="Copiar y pegar")
    for both in ([done, failed], [failed, done]):
        assert "requiere: Copiar y pegar (hecho)" in state(both, all_items)
    # Two items with the same number that disagree.
    twins = [
        item(1, details_md="**Requiere** 3.1."),
        item(2, title="3.1 · Una", status=BacklogItemStatus.DONE),
        item(3, title="3.1 · Otra"),
    ]
    assert "requiere: 3.1 (no consta" in state([], twins)


def test_it_always_fits_and_says_what_is_missing():
    long = "palabra " * 400
    crowd = [
        task(n, status, title=long, error=long, pending_decision_json=asked, updated_at=when)
        for status, asked in [
            (TaskStatus.AWAITING_APPROVAL, json.dumps({**json.loads(DECISION), "summary": long})),
            (TaskStatus.FAILED, None),
            (TaskStatus.RUNNING, None),
            (TaskStatus.QUEUED, None),
            (TaskStatus.COMPLETED, None),
        ]
        for n, when in enumerate(f"2026-12-{day:02}T10:00:00+00:00" for day in range(1, 31))
    ]
    text = state(crowd, [item(n, title=long, details_md=long) for n in range(80)])
    assert len(text) <= MAX_STATE
    sections = {part.split(":")[0]: part.split("\n") for part in text.split("## ")[1:]}
    shown = {name: sum("](/" in line for line in lines) for name, lines in sections.items()}
    assert shown["Esperan tu decisión"] >= 5
    assert all(shown[name] for name in shown if name != "Apartadas a propósito"), shown
    assert "… y 25 más que no aparecen aquí" in text or shown["Esperan tu decisión"] != 5
    # The newest first.
    assert "30-12" in sections["Esperan tu decisión"][1]
    assert "80" in sections["Fichas abiertas del backlog, por prioridad"][0]


def test_secrets_and_odd_titles_do_not_get_through():
    secret = "ghp_" + "a1B2" * 10
    pull = f"https://example.com/{secret}"
    others = [
        "DB_PASSWORD=hunter2hunter2",
        "AWS_SECRET_ACCESS_KEY: 'hunter2hunter2'",
        "postgres://app:hunter2hunter2@db/x",
        "-----BEGIN RSA PRIVATE KEY-----\nhunter2hunter2",
        "/home/hunter2/x",
        "PRIMARY_KEY_SECRET=hunter2hunter2",
        "DB_PASSWORD='hunter2[abc'",
    ]
    for hidden in others:
        assert "hunter2" not in state([task(1, TaskStatus.FAILED, error=hidden)]), hidden
    assert "ghp_" not in state([task(1, TaskStatus.COMPLETED, pr_url=pull)])
    code = [
        'OPENAI_API_KEY = os.environ["X"]',
        "MAX_TOKENS = 120_000",
        "PRIMARY_KEY = item_identifier",
        "+OPENAI_KEY = read(path)",
        "TOKEN=$(cat token)",
    ]
    for plain in code:
        assert plain in task_text(plain), plain
    text = state(
        [
            task(1, TaskStatus.FAILED, title="Lista [rota](x)", error=f"{'x' * 240} {secret}"),
            task(2, TaskStatus.QUEUED, title="dos\nlíneas"),
        ]
    )
    assert "ghp_" not in text
    assert "[Lista (rota)(x)](/tasks/task-0000000001)" in text
    assert "[dos líneas](/tasks/" in text


def task_text(diff: str) -> str:
    return task_state(task(1, TaskStatus.FAILED), [], [], None, MONTH, diff, "demo")


def test_a_key_in_a_diff_does_not_take_the_rest_with_it():
    body = "\n+".join(["MIIEow" + "a1B2c3" * 9] * 5)
    encrypted = "Proc-Type: 4,ENCRYPTED\n+DEK-Info: AES-256-CBC,a1B2\n+\n+" + body
    windows, quoted = encrypted.replace("\n", "\r\n"), body.replace("+", "+> ")
    for cut in (body, encrypted, windows, quoted, body.replace("\n+", "\\n")):
        diff = f"+-----BEGIN RSA PRIVATE KEY-----\n+{cut}\n+def after(value):\n+    return 1"
        text = task_text(diff)
        assert "a1B2" not in text and "Proc-Type" not in text, text
        assert "+def after(value):" in text


@pytest.mark.parametrize("mark", ["+", "-", " "])
def test_a_whole_key_goes_whatever_the_diff_does_with_it(mark):
    body = [
        "Proc-Type: 4,ENCRYPTED",
        "DEK-Info: AES-256-CBC,a1B2",
        "",
        *["MIIE" + "a1B2" * 15] * 25,
    ]
    key = ["-----BEGIN RSA PRIVATE KEY-----", *body, "a1B2==", "-----END RSA PRIVATE KEY-----"]
    text = task_text("\n".join(mark + line for line in [*key, "def after():"]))
    assert "a1B2" not in text and "DEK" not in text, text
    assert f"{mark}def after():" in text


def test_a_number_is_only_harmless_when_it_counts_tokens():
    assert "12345678" not in task_text("DB_PASSWORD=12345678")


@pytest.mark.parametrize(
    "piece", ["KEY", "a-", "KEY ", "x://", "a://:", "-----BEGIN PRIVATE KEY-----", "TOKEN_", "A: "]
)
def test_no_text_keeps_kband_waiting(piece):
    huge = piece * (400_000 // len(piece))
    start = time.process_time()
    task_text(huge)
    assert time.process_time() - start < 2


# -- when the agent gets it ----------------------------------------------------------------------


def told(text: str = "ESTADO-1") -> dict[str, str]:
    return {"text": text, "at": "10:32 del jueves"}


def prompts(tmp_path) -> list[str]:
    """Every part of every message the agent remembers."""
    [memory] = tmp_path.glob("fake-*.json")
    return [part for text in json.loads(memory.read_text()) for part in text.split("\n\n---\n")]


async def talk(engine, thread_id: str, text: str, about_state) -> str:
    engine.send(thread_id, new_id(), text, about_state)
    await idle(engine, thread_id)
    return bodies(engine.store.page(thread_id, limit=200))[-1]


@async_test
async def test_the_state_goes_once_and_again_when_it_changes(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", new_id(), "recuerda", state=told())["id"]
        await idle(engine, tid)
        assert bodies(engine.store.page(tid))[0].count("ESTADO-1") == 1
        # Same state at another time: nothing new to tell.
        seen = await talk(engine, tid, "recuerda", {**told(), "at": "10:40 del jueves"})
        assert seen.count("ESTADO-1") == 1 and "10:40" not in seen
        seen = await talk(engine, tid, "recuerda", told("ESTADO-2"))
        assert (seen.count("ESTADO-1"), seen.count("ESTADO-2")) == (1, 1)
        # Without any state the message goes the same.
        assert "ESTADO-3" not in await talk(engine, tid, "recuerda", None)
        items = engine.store.page(tid, limit=200)
        notes = [i for i in items if i["kind"] == "note"]
        assert [n["data"]["at"] for n in notes] == ["10:32 del jueves"] * 2
        # Back to how it was: the last thing it was told is what counts.
        assert (await talk(engine, tid, "recuerda", told())).count("ESTADO-1") == 2


@async_test
async def test_its_text_is_not_kept(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", new_id(), "hola", state=told())["id"]
        await idle(engine, tid)
        assert "ESTADO-1" in prompts(tmp_path)[0]
    assert b"hola" in (tmp_path / "chat.db").read_bytes()
    for path in tmp_path.glob("chat.db*"):
        assert b"ESTADO" not in path.read_bytes()


@async_test
async def test_an_agent_that_lost_its_memory_gets_it_again(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", new_id(), "hola", state=told())["id"]
        await idle(engine, tid)
        await engine.release(tid)
        # The process is another one, but the agent still remembers.
        await talk(engine, tid, "sigue", told())
        assert prompts(tmp_path) == [
            "Estado de kband a las 10:32 del jueves.\nESTADO-1",
            "hola",
            "sigue",
        ]
        await engine.release(tid)
        for memory in tmp_path.glob("fake-*.json"):
            memory.unlink()
        await talk(engine, tid, "pregunta", told())
        history, state, question = prompts(tmp_path)
        assert "historial" in history and "ESTADO-1" not in history
        assert "ESTADO-1" in state and question == "pregunta"


@async_test
@pytest.mark.parametrize("way", ["draft", "without-state", "stopped-then-draft"])
async def test_a_new_session_that_was_not_told_is_told_later(tmp_path, way):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", new_id(), "hola", state=told())["id"]
        await idle(engine, tid)
        await engine.release(tid)
        if way == "stopped-then-draft":
            engine.send(tid, new_id(), "esto no llega", told())
            engine.cancel(tid)
            await idle(engine, tid)
        else:
            for memory in tmp_path.glob("fake-*.json"):
                memory.unlink()
        # The first thing the new session gets carries no state.
        if way == "without-state":
            await talk(engine, tid, "hola", None)
        else:
            engine.draft(tid, new_id(), "create")
            await idle(engine, tid)
        assert "ESTADO-1" in await talk(engine, tid, "recuerda", told())


@async_test
async def test_a_broken_or_stopped_turn_does_not_count_as_told(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", new_id(), "muere", state=told())["id"]
        await idle(engine, tid)
        assert (await talk(engine, tid, "recuerda", told())).count("ESTADO-1") == 2
        engine.send(tid, new_id(), "eco 500 10", told("ESTADO-2"))
        await until(lambda: "3·" in bodies(engine.store.page(tid, limit=200))[-1])
        engine.cancel(tid)
        await idle(engine, tid)
        assert (await talk(engine, tid, "recuerda", told("ESTADO-2"))).count("ESTADO-2") == 2


@async_test
async def test_a_restart_halfway_does_not_count_as_told(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", new_id(), "eco 500 10", state=told())["id"]
        await until(lambda: any(i["kind"] == "note" for i in engine.store.page(tid)))
    async with running_engine(tmp_path) as engine:
        assert (await talk(engine, tid, "recuerda", told())).count("ESTADO-1") == 2


@async_test
async def test_a_draft_has_no_use_for_it(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", new_id(), "hola", state=told())["id"]
        await idle(engine, tid)
        engine.draft(tid, new_id(), "create")
        await idle(engine, tid)
        assert len([i for i in engine.store.page(tid) if i["kind"] == "note"]) == 1
        assert await ask(engine, tid, "hola")


def test_a_database_of_the_previous_version_keeps_its_threads(tmp_path):
    path = tmp_path / "chat.db"
    store = SqliteChatStore(path)
    tid = store.create_thread("fake", "demo", "Antiguo")["id"]
    store.link(tid, "about", {"item_id": "bl-1", "title": "Cola", "context": "texto"})
    store.close()
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE thread_items DROP COLUMN kind")
    for _ in range(2):
        store = SqliteChatStore(path)
        assert store.thread(tid)["about"] == {"item_id": "bl-1", "title": "Cola"}
        assert [t["id"] for t in store.threads("bl-1")] == [tid]
        assert store.about_context(tid) == "texto"
        store.close()


# -- with both servers ---------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
    with chat_world(tmp_path, monkeypatch, FAST) as both:
        both.repo = tmp_path / "repo"
        both.store = SqliteTaskStore(both.db)
        yield both


def fail(world, title: str = "Avisos", error: str = "Falta la migración") -> str:
    tid = f"task-{uuid.uuid4().hex[:10]}"
    world.store.create_task(tid, str(world.repo), title, "implement", context_brief="ENCARGO")
    world.store.transition_task(tid, TaskStatus.RUNNING)
    world.store.record_step_run(tid, StepRunInput("implement", summary="Hecho a medias"))
    world.store.transition_task(tid, TaskStatus.FAILED, "check", error)
    return tid


def say(http, tid: str, text: str = "recuerda", **more) -> str:
    body = {"client_id": new_id(), "text": text, **more}
    answer = http.post(f"{API}/threads/{tid}/messages", json=body)
    assert answer.status_code == 202, answer.text
    return bodies(wait_idle(http, API, tid)["items"])[-1]


def start(http, path: str = "threads", **more) -> dict:
    body = {"agent": "fake", "client_id": new_id(), "text": "recuerda", **more}
    answer = http.post(f"{API}/{path}", json=body)
    assert answer.status_code == 201, answer.text
    return wait_idle(http, API, answer.json()["id"])


def test_any_thread_knows_the_projects_as_they_are_now(world):
    http = world.http
    stopped = fail(world)
    card = {"repo_alias": "demo", "title": "Cola", "priority": "P1"}
    made = http.post("/api/backlog", json=card).json()["item"]["item_id"]
    page = start(http, repo="demo", time_zone="Europe/Madrid")
    seen = bodies(page["items"])[0]
    for expected in (
        f"[Avisos](/tasks/{stopped}) · demo",
        "«Falta la migración»",
        f"P1 [Cola](/backlog/{made}) · demo",
        "quedan 30 llamadas",
    ):
        assert expected in seen, expected
    assert "ENCARGO" not in seen
    tid = page["thread"]["id"]
    assert say(http, tid, time_zone="Europe/Madrid").count("Estado de kband a las") == 1
    fail(world, "Otra más")
    assert say(http, tid).count("[Otra más]") == 1
    # A thread about an item gets both its text and the state.
    about = bodies(start(http, f"cards/{made}/threads")["items"])[0]
    assert "Backlog Item ID" in about and "[Otra más]" in about


def test_a_thread_about_a_task_knows_it_in_depth(world):
    http = world.http
    tid = fail(world, error="Inicio " + "relleno " * 900 + "FINAL-DEL-ERROR")
    path = f"tasks/{tid}/threads"
    assert http.get(f"{API}/{path}").json() == []
    page = start(http, path)
    assert page["thread"]["about"] == {"task_id": tid, "title": "Avisos"}
    assert page["thread"]["repo"] == "demo"
    seen = bodies(page["items"])[0]
    for expected in (
        "Esta conversación trata de esta tarea",
        "FINAL-DEL-ERROR",
        "[…recortado…]",
        "ENCARGO",
        "implement, intento 1: success · «Hecho a medias»",
        "Cómo recuperarla, según kband",
        "Llamadas que le quedan a este encargo: 6",
    ):
        assert expected in seen, expected
    thread_id = page["thread"]["id"]
    assert [t["id"] for t in http.get(f"{API}/{path}").json()] == [thread_id]
    assert http.get(f"{API}/cards/{tid}/threads").json() == []
    # It is not a backlog item: there is nothing to update, but a new one can come out of it.
    ask_update = {"client_id": new_id(), "mode": "update"}
    assert http.post(f"{API}/threads/{thread_id}/drafts", json=ask_update).status_code == 422
    ask_new = {"client_id": new_id(), "mode": "create"}
    assert http.post(f"{API}/threads/{thread_id}/drafts", json=ask_new).status_code == 202
    wait_idle(http, API, thread_id)
    # What it is told is always the current state of the task.
    world.store.park_task(tid, reason="para enero")
    assert "Apartada a propósito: «para enero»" in say(http, thread_id)
    missing = {"agent": "fake", "client_id": new_id(), "text": "x"}
    assert http.post(f"{API}/tasks/task-nada/threads", json=missing).status_code == 404


def test_open_findings_and_changes_reach_the_agent(world, monkeypatch):
    tid = fail(world)
    finding = {"severity": "MAJOR", "location": "a.py:3", "scenario": "parse", "evidence": "None"}
    report = {"open": [finding] * 9}
    monkeypatch.setattr(SqliteTaskStore, "list_audit_reports", lambda *_: [{"open": []}, report])
    monkeypatch.setattr(
        "compass_factory.adapters.web_api._read_task_diff",
        lambda *_: ("+nuevo\n" * 5000 + "AL-FINAL", "worktree"),
    )
    page = start(world.http, f"tasks/{tid}/threads")
    seen = bodies(page["items"])[0]
    assert "MAJOR en a.py:3: «parse» Observado: «None»" in seen
    assert "… y 1 más que no aparecen aquí" in seen
    assert "```diff\n+nuevo" in seen and "AL-FINAL" not in seen and "[…recortado]" in seen


def test_the_message_goes_even_if_the_state_cannot_be_read(world, monkeypatch):
    def broken(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    tid = fail(world)
    with monkeypatch.context() as patch:
        patch.setattr(chat_state, "project_state", broken)
        page = start(world.http, repo="demo")
        # The agent is told so: what it knew before must not look current.
        assert "no ha podido leer ahora el estado" in bodies(page["items"])[0]
        assert page["items"][1]["data"]["unread"] is True
        # And the task is still there.
        seen = bodies(start(world.http, f"tasks/{tid}/threads")["items"])[0]
        assert "no ha podido leer ahora el estado" in seen and "ENCARGO" in seen
    for part in ("list_step_runs", "list_audit_reports", "diff"):
        with monkeypatch.context() as patch:
            if part == "diff":
                patch.setattr("compass_factory.adapters.web_api._read_task_diff", broken)
            else:
                patch.setattr(SqliteTaskStore, part, broken)
            seen = bodies(start(world.http, f"tasks/{tid}/threads")["items"])[0]
            assert "Se detuvieron y esperan que alguien las mire: 1" in seen, part
            assert ("ENCARGO" in seen) == (part != "list_step_runs"), part
    with monkeypatch.context() as patch:
        odd = {"scenario": "x", "evidence": "y", "location": "\ud800" + "z" * 200_000}
        patch.setattr(SqliteTaskStore, "list_audit_reports", lambda *_: [{"open": [odd]}])
        assert "zzz" in bodies(start(world.http, f"tasks/{tid}/threads")["items"])[0]
    with monkeypatch.context() as patch:
        patch.setattr(chat_state, "balance", broken)
        patch.setattr(chat_state.StateSource, "alias", lambda *_: "demo")
        seen = bodies(start(world.http, f"tasks/{tid}/threads", time_zone="Marte/Norte")["items"])
        assert "No se sabe cuántas llamadas" in seen[0]
        assert "a este encargo: no se sabe" in seen[0]


def test_hours_totals_and_details_are_the_real_ones(world, monkeypatch):
    http = world.http
    for number in range(205):
        world.store.create_task(f"task-c{number:09}", str(world.repo), f"En cola {number}", "spec")
    tid = "task-00000000aa"
    world.store.create_task(tid, str(world.repo), "Avisos", "implement")
    world.store.transition_task(tid, TaskStatus.RUNNING)
    for number in range(15):
        world.store.record_step_run(tid, StepRunInput("check", summary=f"Vuelta {number}."))
    pull = "https://example.com/pull/7"
    world.store.transition_task(tid, TaskStatus.CANCELLED, "deliver", "Cancelada", pr_url=pull)
    leak = "+DB_PASSWORD=hunter2hunter2"
    monkeypatch.setattr(
        "compass_factory.adapters.web_api._read_task_diff", lambda *_: (leak, "worktree")
    )
    asked = []
    balance = chat_state.balance
    monkeypatch.setattr(
        chat_state, "balance", lambda *args: asked.append(args[1]) or balance(*args)
    )
    monkeypatch.setattr(SqliteTaskStore, "get_task", _at_noon(SqliteTaskStore.get_task))
    seen = bodies(start(http, f"tasks/{tid}/threads", time_zone="Asia/Tokyo")["items"])[0]
    assert "En cola: 205" in seen and "y 199 más" in seen
    assert "Último cambio: 24-12 21:00" in seen
    assert "Vuelta 14." in seen and "Vuelta 1." not in seen
    assert f"PR: {pull}. Que exista no significa que esté fusionado." in seen
    assert "Cómo recuperarla, según kband" in seen
    assert "+DB_PASSWORD=" in seen and "hunter2" not in seen
    assert asked == ["", tid]


def _at_noon(get_task):
    def read(store, task_id):
        found = get_task(store, task_id)
        return found and replace(found, updated_at="2026-12-24T12:00:00+00:00")

    return read


def test_a_task_that_is_gone_is_said(world, monkeypatch):
    tid = start(world.http, f"tasks/{fail(world)}/threads")["thread"]["id"]
    monkeypatch.setattr(SqliteTaskStore, "get_task", lambda *_: None)
    assert "ya no existe en kband" in say(world.http, tid)


@pytest.mark.parametrize("can_retry", [True, False])
def test_how_to_recover_is_only_explained_if_it_can_be_done(can_retry):
    integrity = SimpleNamespace(issues=[])
    recovery = SimpleNamespace(
        can_retry=can_retry, recommended_reason="Motivo", dependency_error=None, integrity=integrity
    )
    text = task_state(task(1, TaskStatus.FAILED), [], [], recovery, MONTH, None, "demo")
    assert f"Se puede reintentar: {'sí' if can_retry else 'no'}." in text
    assert ("Se hace con «Reintentar tarea»" in text) == can_retry


def test_the_page_cannot_write_the_state(world):
    forged = {"text": "FALSO", "at": "nunca"}
    page = start(world.http, repo="demo", state=forged, about={"task_id": "x"}, title="FALSO")
    assert "FALSO" not in json.dumps(page) and page["thread"]["about"] is None
    assert "FALSO" not in say(world.http, page["thread"]["id"], state=forged)


def test_a_chat_service_that_ignores_the_state_still_works(world, monkeypatch):
    """As the previous version does with what it does not know."""
    from compass_factory.adapters import chat_service

    monkeypatch.setattr(chat_service, "_state", lambda _body: None)
    page = start(world.http, repo="demo")
    assert [i["kind"] for i in page["items"]] == ["user", "text", "end"]
    assert say(world.http, page["thread"]["id"], "hola") == "Recibido: hola"
