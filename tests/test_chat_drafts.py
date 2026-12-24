"""Threads about a backlog item and the proposals written in them (Spec 41, CA-1 to CA-3)."""

from __future__ import annotations

import uuid

import httpx
import pytest
from support.chat import (
    TOKEN,
    ask,
    async_test,
    begin,
    bodies,
    build_engine,
    idle,
    running_engine,
    serve,
    until,
    wait_idle,
)

from compass_factory.adapters.chat_service import create_chat_app
from compass_factory.core.chat_draft import can_rewrite, parse_card, render_card

CARD = {
    "title": "Cola más rápida",
    "summary": "Menos espera entre tareas.",
    "priority": "P1",
    "details_md": "## Objetivo\nQue la cola no espere.\n\n- Uno\n- Dos",
}
ABOUT = {"item_id": "bl-1", "title": "Cola más rápida", "context": "FICHA-Y-FASE"}


def new_id() -> str:
    return uuid.uuid4().hex


async def about_thread(engine, text: str = "recuerda", about=ABOUT) -> str:
    thread_id = engine.open_thread("fake", "demo", new_id(), text, about)["id"]
    await idle(engine, thread_id)
    return thread_id


async def propose(engine, thread_id: str, mode: str = "create", **current):
    engine.draft(thread_id, new_id(), mode, **current)
    await idle(engine, thread_id)
    page = engine.store.page(thread_id)
    drafts = [item for item in page if item["kind"] == "draft"]
    return drafts[-1], page[-1]


# -- format ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "card",
    [
        CARD,
        {**CARD, "summary": "", "details_md": ""},
        {**CARD, "details_md": "Detalles:\nTítulo: no es un título\n```\nPrioridad: P0\n```"},
        {**CARD, "title": "Título: raro · 🙂"},
        {**CARD, "title": "largo " * 60 + "fin", "summary": "Una línea.\n\nY otra."},
    ],
)
def test_a_card_survives_being_written_and_read(card):
    assert parse_card(f"Aquí va:\n\n{render_card(card)}\n\n¿Te vale?") == card


def test_reading_tolerates_what_models_usually_change():
    fields = "**Titulo:** Uno\n**prioridad**: p0\n**Detalles:** Primera\nsegunda"
    assert parse_card(f"```\n<<<FICHA\n{fields}\nFICHA>>>\n```") == {
        "title": "Uno",
        "summary": "",
        "priority": "P0",
        "details_md": "Primera\nsegunda",
    }


def test_windows_line_ends_are_not_part_of_the_text():
    assert parse_card(render_card(CARD).replace("\n", "\r\n")) == CARD


@pytest.mark.parametrize("label", ["## Detalles", "## Detalles:", "**Detalles**", "Detalles"])
def test_the_details_are_found_under_any_usual_heading(label):
    text = render_card(CARD).replace("Detalles:", label)
    assert parse_card(text) == CARD


@pytest.mark.parametrize("written", ["**P0**", "`P0`", "[P0]", "Alta (P0)", "p0"])
def test_the_priority_is_read_however_it_is_written(written):
    assert parse_card(render_card({**CARD, "priority": written}))["priority"] == "P0"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Claro, aquí tienes la ficha.",
        render_card(CARD).replace("FICHA>>>", ""),
        "<<<FICHA\nResumen: sin título\nDetalles:\nalgo\nFICHA>>>",
        "<<<FICHA\nTítulo:\nDetalles:\nalgo\nFICHA>>>",
        # Without its details, or with text nobody would see, it is not whole.
        "<<<FICHA\nTítulo: Uno\nPrioridad: P1\nFICHA>>>",
        render_card(CARD).replace("Detalles:", "Descripción:"),
        render_card(CARD).replace("Detalles:", "Una nota suelta\nDetalles:"),
        render_card(CARD).replace("Título:", "Una nota suelta\nTítulo:"),
        # Two items: saving one would drop the other.
        f"{render_card(CARD)}\n\n{render_card({**CARD, 'title': 'Otra'})}",
        # Marks inside the text itself: any guess could drop part of it.
        render_card({**CARD, "details_md": f"antes\n{render_card(CARD)}\ndespués"}),
        render_card({**CARD, "details_md": "antes\nFICHA>>>\ndespués"}),
        render_card({**CARD, "details_md": "antes\n<<<FICHA\ndespués"}),
        render_card({**CARD, "details_md": f"antes\nFICHA>>>\n{render_card(CARD)[:-9]}"}),
    ],
)
def test_an_incomplete_card_is_not_a_card(text):
    assert parse_card(text) is None


@pytest.mark.parametrize("written", ["urgente", "", "P0, P1, P2 o P3"])
def test_a_priority_that_cannot_be_read_is_not_guessed(written):
    assert parse_card(render_card({**CARD, "priority": written}))["priority"] == ""


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, True),
        ({"details_md": "\n- con líneas alrededor\n\n"}, True),
        ({"summary": "Primera.\nDetalles: segunda"}, False),
        ({"details_md": render_card(CARD)}, False),
        ({"title": "x" * 501}, False),
    ],
)
def test_only_items_that_come_back_whole_can_be_rewritten(changes, expected):
    assert can_rewrite({**CARD, **changes}) is expected


# -- threads about an item -------------------------------------------------------------------


@async_test
async def test_the_agent_gets_the_item_once_and_again_if_it_loses_the_session(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await about_thread(engine)
        first = bodies(engine.store.page(thread_id))[-1]
        assert first.count("FICHA-Y-FASE") == 1
        again = bodies(await ask(engine, thread_id, "recuerda"))[-1]
        assert again.count("FICHA-Y-FASE") == 1  # Its own memory of the first message.

        await engine.release(thread_id)
        for path in tmp_path.glob("fake-*.json"):
            path.unlink()
        items = await ask(engine, thread_id, "recuerda")
        assert "FICHA-Y-FASE" in bodies(items)[-1]
        assert [i["data"]["reason"] for i in items if i["kind"] == "note"] == ["context_restored"]


@async_test
async def test_the_item_reaches_the_agent_even_if_the_first_try_was_stopped(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = engine.open_thread("fake", "demo", new_id(), "recuerda", ABOUT)["id"]
        engine.cancel(thread_id)
        await idle(engine, thread_id)
        assert "FICHA-Y-FASE" in bodies(await ask(engine, thread_id, "recuerda"))[-1]


@async_test
async def test_an_item_has_many_threads_and_a_thread_one_item(tmp_path):
    async with running_engine(tmp_path) as engine:
        one, two = await about_thread(engine), await about_thread(engine)
        free = await begin(engine, "hola")
        assert [t["id"] for t in engine.store.threads("bl-1")] == [two, one]
        assert engine.store.thread(one)["about"] == {"item_id": "bl-1", "title": "Cola más rápida"}
        assert engine.store.thread(free)["about"] is None
        assert engine.store.threads("otra") == []


# -- proposals -------------------------------------------------------------------------------


@async_test
async def test_a_proposal_has_every_field_and_keeps_the_conversation_readable(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await begin(engine, "hola")
        draft, end = await propose(engine, thread_id)
        assert draft["status"] == "done"
        assert draft["data"]["mode"] == "create"
        assert draft["data"]["card"] == {
            "title": "Avisar al terminar",
            "summary": "Un aviso cuando acaba una tarea.",
            "priority": "P1",
            "details_md": "## Objetivo\nSaber que una tarea ha acabado sin mirar la pantalla.\n\n"
            "## Criterios\n- Llega un aviso al terminar.",
        }
        assert end["data"]["reason"] == "end_turn"
        asked = engine.store.page(thread_id)[-3]
        # The person sees what they pressed, not the instructions.
        assert (asked["kind"], asked["body"]) == ("user", "Crear ficha")
        assert "Avisar al terminar" in engine.store.transcript(thread_id, 10_000)


@async_test
async def test_an_update_starts_from_the_text_it_is_given(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await about_thread(engine)
        draft, _ = await propose(
            engine, thread_id, "update", card=CARD, base_rev="r1", context="FICHA-NUEVA"
        )
        assert draft["data"]["card"] == {
            **CARD,
            "details_md": CARD["details_md"] + "\n- Avisar al terminar.",
        }
        assert draft["data"]["base_rev"] == "r1"
        assert draft["data"]["item_id"] == "bl-1"
        # From now on a lost session is restored with the newer text.
        assert engine.store.about_context(thread_id) == "FICHA-NUEVA"


@async_test
async def test_an_unreadable_priority_never_changes_the_one_of_the_item(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await about_thread(engine, "ficha-sin-prioridad")
        new, _ = await propose(engine, thread_id)
        assert new["data"]["card"]["priority"] == "P2"  # The one kband gives to any new item.
        update, end = await propose(engine, thread_id, "update", card=CARD, base_rev="r1")
        assert "card" not in update["data"]
        assert end["data"]["draft"] == "missing"


@async_test
async def test_the_last_message_with_a_whole_item_is_the_proposal(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await begin(engine, "ficha-dos-mensajes")
        await propose(engine, thread_id)
        drafts = [item for item in engine.store.page(thread_id) if item["kind"] == "draft"]
        assert [draft["data"].get("card", {}).get("title") for draft in drafts] == [None, "Segunda"]


@async_test
async def test_a_whole_item_in_an_unfinished_turn_is_not_offered(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await begin(engine, "ficha-y-sigue")
        engine.draft(thread_id, new_id(), "create")
        await until(lambda: "FICHA>>>" in engine.store.page(thread_id)[-1]["body"])
        engine.cancel(thread_id)
        await idle(engine, thread_id)
        page = engine.store.page(thread_id)
        assert page[-1]["data"]["reason"] == "cancelled"
        assert not any("card" in item["data"] for item in page)


@async_test
async def test_a_proposal_belongs_to_its_thread(tmp_path):
    async with running_engine(tmp_path) as engine:
        mine, other = await begin(engine, "hola"), await begin(engine, "hola")
        draft, _ = await propose(engine, mine)
        assert engine.proposal(mine, draft["id"])
        assert engine.proposal(other, draft["id"]) is None
        with pytest.raises(KeyError):
            engine.saved(other, draft["id"], "bl-9", "Avisar")


@pytest.mark.parametrize("wrong", ["ficha-sin-formato", "ficha-cortada"])
@async_test
async def test_a_bad_answer_is_not_a_proposal(tmp_path, wrong):
    async with running_engine(tmp_path) as engine:
        thread_id = await begin(engine, wrong)
        draft, end = await propose(engine, thread_id)
        assert "card" not in draft["data"]
        assert end["data"]["draft"] == "missing"


@async_test
async def test_a_stopped_proposal_offers_nothing(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await begin(engine, "hola")
        engine.draft(thread_id, new_id(), "create")
        engine.cancel(thread_id)
        await idle(engine, thread_id)
        page = engine.store.page(thread_id)
        assert page[-1]["data"]["reason"] == "cancelled"
        assert not any("card" in item["data"] for item in page)


@async_test
async def test_asking_twice_with_the_same_id_is_one_proposal(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await begin(engine, "hola")
        same = new_id()
        assert (
            engine.draft(thread_id, same, "create")["id"]
            == engine.draft(thread_id, same, "create")["id"]
        )
        await idle(engine, thread_id)
        assert len([i for i in engine.store.page(thread_id) if i["kind"] == "draft"]) == 1


@async_test
async def test_a_saved_proposal_is_noted_once_and_links_the_item(tmp_path):
    async with running_engine(tmp_path) as engine:
        thread_id = await begin(engine, "hola")
        draft, _ = await propose(engine, thread_id)
        queue = engine.hub.subscribe(thread_id)
        noted = engine.saved(thread_id, draft["id"], "bl-9", "Avisar")
        assert noted["data"]["saved"] == {"item_id": "bl-9", "title": "Avisar"}
        assert engine.saved(thread_id, draft["id"], "bl-9", "Avisar")["rev"] == noted["rev"]
        assert queue.qsize() == 1
        assert [t["id"] for t in engine.store.threads("bl-9")] == [thread_id]
        assert engine.store.thread(thread_id)["about"] is None


# -- service ---------------------------------------------------------------------------------


@pytest.fixture
def http(tmp_path):
    with serve(create_chat_app(lambda: build_engine(tmp_path), TOKEN)) as url:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        with httpx.Client(base_url=f"{url}/api", headers=headers, timeout=10) as client:
            yield client


def test_service_relates_threads_and_items(http):
    body = {"agent": "fake", "repo": "demo", "client_id": new_id(), "text": "recuerda"}
    made = http.post("/cards/bl-1/threads", json={**body, "title": "Cola", "context": "SECRETO"})
    assert made.status_code == 201
    tid = made.json()["id"]
    wait_idle(http, "", tid)
    assert http.get("/cards/bl-1/threads").json()[0]["id"] == tid
    assert made.json()["about"] == {"item_id": "bl-1", "title": "Cola"}
    # The context is for the agent: no answer to the page carries it.
    assert "SECRETO" not in made.text + http.get("/threads").text
    assert http.get("/cards/con espacio/threads").status_code == 422

    update = {"client_id": new_id(), "mode": "update", "card": CARD, "base_rev": "r1"}
    asked = http.post(f"/threads/{tid}/drafts", json={**update, "context": "NUEVO"})
    assert asked.status_code == 202
    draft = next(i for i in wait_idle(http, "", tid)["items"] if i["kind"] == "draft")
    read = http.get(f"/threads/{tid}/drafts/{draft['id']}").json()
    assert (read["thread"]["id"], read["draft"]["data"]["mode"]) == (tid, "update")
    saved = {"item_id": "bl-1", "title": "Cola"}
    noted = http.post(f"/threads/{tid}/drafts/{draft['id']}/saved", json=saved)
    assert noted.json()["data"]["saved"] == saved


def test_service_refuses_what_makes_no_sense(http):
    body = {"agent": "fake", "repo": "demo", "client_id": new_id(), "text": "ficha-cortada"}
    tid = http.post("/threads", json=body).json()["id"]
    page = wait_idle(http, "", tid)
    ask_update = {"client_id": new_id(), "mode": "update", "card": CARD, "base_rev": "r1"}
    assert http.post(f"/threads/{tid}/drafts", json=ask_update).status_code == 422
    assert http.post(f"/threads/{tid}/drafts", json={"mode": "create"}).status_code == 422
    http.post(f"/threads/{tid}/drafts", json={"client_id": new_id(), "mode": "create"})
    incomplete = next(i for i in wait_idle(http, "", tid)["items"] if i["kind"] == "draft")
    # A message, an unfinished proposal and one that does not exist cannot be read as proposals.
    for item_id in (page["items"][0]["id"], incomplete["id"], "f" * 32):
        assert http.get(f"/threads/{tid}/drafts/{item_id}").status_code == 404
        saved = {"item_id": "bl-1", "title": "x"}
        answer = http.post(f"/threads/{tid}/drafts/{item_id}/saved", json=saved)
        assert answer.status_code == 404
