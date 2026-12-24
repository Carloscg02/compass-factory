"""The chat and the backlog together, with both servers really running (Spec 41, CA-1 to CA-9)."""

from __future__ import annotations

import sqlite3
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from support.chat import TOKEN, build_engine, build_kband, serve, session, wait_idle

from compass_factory.adapters import chat_cards
from compass_factory.adapters.chat_service import create_chat_app

API = "/api/chat"
FORM = {"title": "Revisada", "summary": "s", "details_md": "- a mano", "priority": "P0"}


def new_id() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def world(tmp_path: Path, monkeypatch):
    """kband with the repository `demo`, its chat service, and a session."""
    engines = []

    def build():
        engines.append(build_engine(tmp_path))
        return engines[0]

    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "master", str(repo)], check=True)
    author = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    commit = ["commit", "-q", "--allow-empty", "-m", "Primer cambio visible"]
    subprocess.run(["git", "-C", str(repo), *author, *commit], check=True)
    config = tmp_path / "factory.yaml"
    config.write_text(f"web:\n  repos:\n    demo: {repo}\n    solo-kband: {repo}\n")
    with serve(create_chat_app(build, TOKEN)) as chat_url:
        extra = ["--global-config", str(config)]
        app, _ = build_kband(tmp_path, monkeypatch, chat_url, extra=extra)
        with serve(app) as url, session(url) as http:
            yield SimpleNamespace(http=http, engine=engines[0], app=app, db=tmp_path / "factory.db")


def new_item(http, **fields) -> dict:
    body = {"repo_alias": "demo", "title": "Cola", "details_md": "- original", **fields}
    answer = http.post("/api/backlog", json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()["item"]


def item_of(http, item_id: str) -> dict:
    return http.get(f"/api/backlog/{item_id}").json()["item"]


def items_of(http) -> list[dict]:
    return http.get("/api/backlog").json()["items"]


def discuss(http, item_id: str, text: str = "recuerda") -> str:
    body = {"agent": "fake", "client_id": new_id(), "text": text}
    answer = http.post(f"{API}/cards/{item_id}/threads", json=body)
    assert answer.status_code == 201, answer.text
    wait_idle(http, API, answer.json()["id"])
    return answer.json()["id"]


def talk(http, text: str = "hola", repo: str = "demo") -> str:
    body = {"agent": "fake", "repo": repo, "client_id": new_id(), "text": text}
    tid = http.post(f"{API}/threads", json=body).json()["id"]
    wait_idle(http, API, tid)
    return tid


def propose(http, tid: str, mode: str) -> dict:
    asked = http.post(f"{API}/threads/{tid}/drafts", json={"client_id": new_id(), "mode": mode})
    assert asked.status_code == 202, asked.text
    return [i for i in wait_idle(http, API, tid)["items"] if i["kind"] == "draft"][-1]


def save(http, tid: str, draft: dict, **fields):
    return http.post(f"{API}/threads/{tid}/drafts/{draft['id']}/save", json={**FORM, **fields})


def test_discussing_gives_the_agent_the_item_its_phase_and_the_repository(world):
    http = world.http
    phase = new_item(http, title="Fase 3", kind="phase", details_md="Texto de la fase")
    item = new_item(http, parent_id=phase["item_id"])
    tid = discuss(http, item["item_id"])
    page = http.get(f"{API}/threads/{tid}").json()
    seen = page["items"][1]["body"]
    for expected in ("Fase 3", "Texto de la fase", "Cola", "- original", "Primer cambio visible"):
        assert expected in seen
    # Talking is not making progress: the item keeps its state.
    assert item_of(http, item["item_id"]) == item
    assert page["thread"]["about"] == {"item_id": item["item_id"], "title": "Cola"}
    other = discuss(http, item["item_id"])
    listed = http.get(f"{API}/cards/{item['item_id']}/threads").json()
    assert [thread["id"] for thread in listed] == [other, tid]


def test_creating_needs_the_person_and_saves_what_they_reviewed(world):
    http = world.http
    phase = new_item(http, title="Fase", kind="phase")
    tid = talk(http)
    draft = propose(http, tid, "create")
    assert len(items_of(http)) == 1
    answer = save(http, tid, draft, parent_id=phase["item_id"])
    assert answer.status_code == 200, answer.text
    item = answer.json()["item"]
    assert answer.json()["noted"] is True
    assert {name: item[name] for name in FORM} == FORM
    assert (item["parent_id"], item["status"], item["repo_alias"]) == (
        phase["item_id"],
        "OPEN",
        "demo",
    )
    draft = [i for i in http.get(f"{API}/threads/{tid}").json()["items"] if i["kind"] == "draft"][0]
    assert draft["data"]["saved"] == {"item_id": item["item_id"], "title": "Revisada"}
    assert [t["id"] for t in http.get(f"{API}/cards/{item['item_id']}/threads").json()] == [tid]


def test_saving_a_new_item_twice_or_at_once_makes_one(world):
    http = world.http
    tid = talk(http)
    draft = propose(http, tid, "create")
    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(lambda _: save(http, tid, draft), range(6)))
    assert {answer.status_code for answer in answers} == {200}
    assert len(items_of(http)) == 1
    # Two proposals of the same thread are two items.
    assert save(http, tid, propose(http, tid, "create")).status_code == 200
    assert len(items_of(http)) == 2


def test_a_correction_after_a_lost_answer_is_not_dropped_in_silence(world):
    http = world.http
    tid = talk(http)
    draft = propose(http, tid, "create")
    save(http, tid, draft)  # It was saved, but the person never saw the answer.
    answer = save(http, tid, draft, details_md="- corregido")
    assert (answer.status_code, "ya se guardó" in answer.json()["detail"]) == (409, True)
    # Nothing is written until the person compares the correction with what was saved.
    [item] = items_of(http)
    assert (item, item["details_md"]) == (answer.json()["item"], FORM["details_md"])
    again = save(http, tid, draft, details_md="- corregido", base_rev=item["content_rev"])
    assert (again.status_code, again.json()["item"]["details_md"]) == (200, "- corregido")
    assert len(items_of(http)) == 1
    late = save(http, tid, draft, details_md="- tarde", base_rev=item["content_rev"])
    assert (late.status_code, late.json()["item"]) == (409, again.json()["item"])
    http.delete(f"/api/backlog/{item['item_id']}")
    gone = save(http, tid, draft, base_rev=again.json()["item"]["content_rev"])
    assert (gone.status_code, items_of(http)) == (404, [])


def test_spaces_around_the_summary_are_not_another_text(world):
    http = world.http
    tid = talk(http)
    draft = propose(http, tid, "create")
    for _ in range(2):
        assert save(http, tid, draft, title=" Cola ", summary=" s ").status_code == 200


def test_a_repeated_save_also_minds_the_phase(world):
    http = world.http
    phase = new_item(http, title="Fase", kind="phase")
    tid = talk(http)
    draft = propose(http, tid, "create")
    save(http, tid, draft)
    answer = save(http, tid, draft, parent_id=phase["item_id"])
    assert (answer.status_code, "fase" in answer.json()["detail"]) == (409, True)


def test_an_item_the_agent_could_not_return_whole_is_not_sent_to_be_rewritten(world):
    http = world.http
    item = new_item(http, details_md="Formato:\n<<<FICHA\nTítulo: ejemplo\nFICHA>>>")
    tid = discuss(http, item["item_id"])
    asked = http.post(f"{API}/threads/{tid}/drafts", json={"client_id": new_id(), "mode": "update"})
    assert (asked.status_code, "Edítala" in asked.json()["detail"]) == (422, True)


def test_a_cut_between_both_servers_neither_repeats_nor_loses_the_link(world, monkeypatch):
    http, original = world.http, chat_cards.ask_service
    tid = talk(http)
    draft = propose(http, tid, "create")

    def cut(link, method, path, *args):
        if path.endswith("/saved"):
            raise chat_cards.HTTPException(503, "caído")
        return original(link, method, path, *args)

    monkeypatch.setattr(chat_cards, "ask_service", cut)
    first = save(http, tid, draft).json()
    assert first["noted"] is False
    monkeypatch.setattr(chat_cards, "ask_service", original)
    second = save(http, tid, draft).json()
    assert second["noted"] is True
    assert second["item"]["item_id"] == first["item"]["item_id"]
    assert len(items_of(http)) == 1


def test_an_item_deleted_after_being_created_does_not_come_back(world):
    http = world.http
    tid = talk(http)
    draft = propose(http, tid, "create")
    item_id = save(http, tid, draft).json()["item"]["item_id"]
    http.delete(f"/api/backlog/{item_id}")
    assert save(http, tid, draft).status_code == 410
    assert items_of(http) == []


def test_updating_starts_from_the_current_text_and_keeps_everything_else(world):
    http = world.http
    item = new_item(http)
    tid = discuss(http, item["item_id"])
    # Changed by hand after the conversation began: the proposal has to include it.
    http.patch(f"/api/backlog/{item['item_id']}", json={"details_md": "- original\n- a mano"})
    http.patch(f"/api/backlog/{item['item_id']}", json={"status": "DONE"})
    draft = propose(http, tid, "update")
    card = draft["data"]["card"]
    assert card["details_md"] == "- original\n- a mano\n- Avisar al terminar."
    before = item_of(http, item["item_id"])
    answer = save(http, tid, draft, **card)
    assert answer.status_code == 200, answer.text
    after = answer.json()["item"]
    changed = {name for name in after if after[name] != before[name]}
    assert changed == {"details_md", "content_rev", "updated_at"}
    assert save(http, tid, draft, **card).status_code == 200


def test_a_conflict_is_told_and_can_be_solved_knowing_the_new_text(world):
    http = world.http
    item = new_item(http)
    tid = discuss(http, item["item_id"])
    draft = propose(http, tid, "update")
    http.patch(f"/api/backlog/{item['item_id']}", json={"details_md": "- de otra pantalla"})
    answer = save(http, tid, draft)
    assert answer.status_code == 409
    assert "cambió" in answer.json()["detail"]
    current = item_of(http, item["item_id"])
    assert current["details_md"] == "- de otra pantalla"
    solved = save(http, tid, draft, base_rev=current["content_rev"])
    assert solved.json()["item"]["details_md"] == FORM["details_md"]


def test_what_cannot_be_done_is_explained(world):
    http = world.http
    ask = {"client_id": new_id(), "mode": "update"}
    assert http.post(f"{API}/threads/{talk(http)}/drafts", json=ask).status_code == 422
    body = {"agent": "fake", "client_id": new_id(), "text": "hola"}
    assert http.post(f"{API}/cards/bl-no/threads", json=body).status_code == 404
    elsewhere = new_item(http, repo_alias="solo-kband")
    answer = http.post(f"{API}/cards/{elsewhere['item_id']}/threads", json=body)
    assert (answer.status_code, "repositorio" in answer.json()["detail"]) == (422, True)

    huge = new_item(http, details_md="a" * 50_000)
    tid = discuss(http, huge["item_id"], "hola")
    answer = http.post(f"{API}/threads/{tid}/drafts", json=ask)
    assert (answer.status_code, "larga" in answer.json()["detail"]) == (422, True)

    gone = new_item(http)
    tid = discuss(http, gone["item_id"])
    draft = propose(http, tid, "update")
    http.delete(f"/api/backlog/{gone['item_id']}")
    assert save(http, tid, draft).status_code == 404
    assert http.post(f"{API}/threads/{tid}/drafts", json=ask).status_code == 404
    # The conversation itself goes on.
    sent = {"client_id": new_id(), "text": "hola"}
    assert http.post(f"{API}/threads/{tid}/messages", json=sent).status_code == 202


def test_a_phase_deleted_meanwhile_is_explained(world):
    http = world.http
    tid = talk(http)
    answer = save(http, tid, propose(http, tid, "create"), parent_id="bl-borrada")
    assert (answer.status_code, answer.json()["detail"]) == (422, "La fase elegida ya no existe.")
    assert items_of(http) == []


def test_a_very_long_title_does_not_stop_the_conversation(world):
    item = new_item(world.http)
    item_id = item["item_id"]
    # The API limits titles, but an imported item may have a longer one.
    with sqlite3.connect(world.db) as db:
        db.execute("UPDATE backlog_items SET title = ? WHERE item_id = ?", ("x" * 700, item_id))
    assert discuss(world.http, item_id)


def test_a_wrong_form_changes_nothing(world):
    http = world.http
    tid = talk(http)
    draft = propose(http, tid, "create")
    for wrong in ({"title": " "}, {"priority": "P9"}, {"parent_id": "bl-no"}, {"details_md": None}):
        assert save(http, tid, draft, **wrong).status_code in (400, 422), wrong
    assert items_of(http) == []


def test_the_page_cannot_write_what_only_kband_writes(world):
    http = world.http
    tid = talk(http)
    draft = propose(http, tid, "create")
    path = f"{API}/threads/{tid}/drafts/{draft['id']}"
    assert http.post(f"{path}/saved", json={"item_id": "x", "title": "x"}).status_code == 404
    assert http.get(path).status_code in (404, 405)
    with session(str(http.base_url)) as stranger:
        stranger.headers.pop("authorization")
        for route in ("cards/x/threads", f"threads/{tid}/drafts", f"threads/{tid}/drafts/x/save"):
            assert stranger.post(f"{API}/{route}", json={}).status_code == 401


def test_the_backlog_does_not_need_the_chat(tmp_path, monkeypatch):
    config = tmp_path / "factory.yaml"
    config.write_text(f"web:\n  repos:\n    demo: {tmp_path}\n")
    extra = ["--global-config", str(config)]
    for chat_url, expected in ((None, 404), ("http://127.0.0.1:9", 503)):
        app, _ = build_kband(tmp_path, monkeypatch, chat_url, extra=extra)
        with serve(app) as url, session(url) as http:
            item = new_item(http)
            body = {"agent": "fake", "client_id": new_id(), "text": "hola"}
            route = f"{API}/cards/{item['item_id']}/threads"
            assert http.post(route, json=body).status_code == expected
            assert http.get(route).status_code == expected
            patched = http.patch(f"/api/backlog/{item['item_id']}", json={"title": "Otra"})
            assert patched.json()["item"]["title"] == "Otra"
