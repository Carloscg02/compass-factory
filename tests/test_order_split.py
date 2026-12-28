"""Spec 43, delivery B. Dividing an order loses neither its criteria nor its limits."""

import json
import threading
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from order_contract_support import agree
from test_backlog_discovery_integration import _setup_services
from test_order_contract import ORDER, QUESTION, discovery_brief
from test_web_api import TEST_TOKEN, _build_web_context
from typer.testing import CliRunner

from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.web_api import create_web_app
from compass_factory.cli import app
from compass_factory.core.contract import load_contract, read_block
from compass_factory.core.delivery_report import summarize_delivery
from compass_factory.core.discovery import build_discovery_prompt, parse_discovery_response_full
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemStatus,
    BacklogPriority,
    BacklogSplitProposal,
)

TWO = (
    ORDER.replace(
        "decisiones:",
        "  - {id: CA-2, texto: se avisa al guardar, prueba: visual-check}\n"
        "  - {id: CA-3, texto: hay un atajo, prueba: visual-check, esencial: no}\n"
        f'decisiones:\n  - pregunta: "{QUESTION}"\n    respuesta: ""',
    )
    .replace("prohibir: []", "prohibir: [src/claves.py]")
    .replace("dependencias: []", "dependencias: [3.2a]")
)


def part(title, criteria=(), allowed=(), **kwargs):
    return BacklogSplitProposal(title, criteria=tuple(criteria), allowed=tuple(allowed), **kwargs)


PARTS = [part("guardar", ["CA-1"], ["src/"]), part("avisar", ["CA-2", "CA-3"], summary="Avisa")]


def split_lab(tmp_path, details=TWO, kind=BacklogItemKind.FEATURE, answer="listo"):
    repo, cfg, store, _, discovery, backlog = _setup_services(tmp_path, [answer])
    phase = backlog.create_item(
        repo_alias="demo", repo_path=repo, title="fase", kind=BacklogItemKind.PHASE,
        details_md=details if kind == BacklogItemKind.PHASE else "",
    )
    item = phase
    if kind == BacklogItemKind.FEATURE:
        item = backlog.create_item(
            repo_alias="demo", repo_path=repo, title="encargo", details_md=details,
            parent_id=phase.item_id,
        )
    item, session, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    return cfg, store, discovery, backlog, item, session


def count(store):
    return len(store.list_backlog_items(include_archived=True))


# CA-14 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(BacklogItemKind))
def test_every_part_copies_the_criteria_that_it_cites(tmp_path, kind):
    _, _, _, backlog, item, session = split_lab(tmp_path, kind=kind)
    origin, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    first, second = (read_block(p.details_md)[0] for p in parts)
    assert [c.text for c in first.criteria] == ["el valor guardado cambia"]
    assert [(c.id, c.essential) for c in second.criteria] == [("CA-2", True), ("CA-3", False)]
    assert second.outcome == "Avisa" and first.outcome == "guardar"
    is_phase = kind == BacklogItemKind.PHASE
    assert {p.parent_id for p in parts} == {item.item_id if is_phase else item.parent_id}
    assert (origin.status == BacklogItemStatus.ARCHIVED) is not is_phase


@pytest.mark.parametrize(
    ("parts", "named"),
    [
        ([part("a", ["CA-1"])], "CA-2"),
        ([part("a"), part("b", details_md="- Criterio (CA-1) y CA-2")], "CA-1, CA-2"),
        ([part("a", ["CA-1", "CA-2", "CA-9"])], "CA-9"),
        ([part("a", ["CA-1", "CA-2"], ["deploy/"])], "deploy/"),
        ([part("a", ["CA-1", "CA-2"], ["src/../deploy"])], "deploy"),
        ([part("a", ["CA-1", "CA-2"]), part(" ")], "título"),
        ([part("a", ["CA-1", "CA-2"]), part("A")], "título"),
    ],
)
def test_a_split_that_loses_or_widens_something_creates_nothing(tmp_path, parts, named):
    _, store, _, backlog, item, session = split_lab(tmp_path)
    before = count(store)
    with pytest.raises(ValueError, match=named):
        backlog.apply_discovery_split(session.session_id, proposals=parts)
    assert count(store) == before
    assert backlog.get_item(item.item_id).status != BacklogItemStatus.ARCHIVED


def test_a_part_can_set_the_scope_that_the_order_left_open(tmp_path):
    lines = [line for line in TWO.splitlines() if "permitir" not in line]
    _, _, _, backlog, _, session = split_lab(tmp_path, "\n".join(lines))
    _, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    first, second = (read_block(p.details_md)[0] for p in parts)
    assert first.allowed == ("src/",) and second.allowed == ()
    assert first.forbidden == second.forbidden == ("src/claves.py",)


def test_an_unreadable_contract_is_not_split_as_if_it_had_none(tmp_path):
    broken = TWO.replace("version: 2", "version: 2\notro: x")
    _, store, _, backlog, _, session = split_lab(tmp_path, broken)
    before = count(store)
    with pytest.raises(ValueError, match="otro"):
        backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    assert count(store) == before


def test_a_phase_without_contract_is_still_divided_as_text(tmp_path):
    _, _, _, backlog, _, session = split_lab(tmp_path, "Ideas", BacklogItemKind.PHASE)
    proposal = BacklogSplitProposal("a", details_md="Haz esto")
    _, (child,) = backlog.apply_discovery_split(session.session_id, proposals=[proposal])
    assert child.details_md == "Haz esto"


def test_discovery_cites_criteria_in_the_same_answer(tmp_path):
    prompt = build_discovery_prompt(tmp_path, "idea", (), "hola")
    assert "Never split by file" in prompt and "criterios: [CA-1]" in prompt
    answer = (
        f"{discovery_brief()}\n---BACKLOG_SPLIT---\n- title: Guardar\n  criterios: [CA-1]\n"
        "  permitir: src/\n---END_BACKLOG_SPLIT---"
    )
    (proposal,) = parse_discovery_response_full(answer)[2]
    assert proposal.criteria == ("CA-1",) and proposal.allowed == ("src/",)
    _, store, _, backlog, item, session = split_lab(tmp_path, "", answer=answer)
    assert store.get_discovery_session(session.session_id).latest_split == (proposal,)
    _, (child,) = backlog.apply_discovery_split(session.session_id)
    assert read_block(child.details_md)[0].allowed == ("src/",)


def refined(old, new):
    """What Discovery answers when it changes the contract of the item."""
    assert old in TWO
    block = TWO.replace(old, new)
    return discovery_brief(block[block.index("```contrato") :])


CA_2 = "  - {id: CA-2, texto: se avisa al guardar, prueba: visual-check}\n"


@pytest.mark.parametrize(
    ("old", "new", "said"),
    [
        (CA_2, "", "CA-2"),
        (CA_2, CA_2.replace("check}", "check, esencial: no}"), "CA-2"),
        (CA_2, CA_2.replace("se avisa", "quizá se avisa"), "CA-2"),
        ("esencial: no}", "esencial: sí}", "CA-3"),
        ("permitir: [", "permitir: [deploy/, ", "qué se puede cambiar"),
        ("permitir: [", "permitir: [src/] #", "qué se puede cambiar"),
        ("prohibir: [src/claves.py]", "prohibir: []", "la prohibición de src/claves.py"),
        ("dependencias: [3.2a]", "dependencias: []", "la dependencia 3.2a"),
        ("respuesta: un entero", "respuesta: un texto", "«"),
        ('respuesta: ""', "respuesta: no", QUESTION),
    ],
)
def test_a_person_settles_what_the_conversation_changed(tmp_path, old, new, said):
    _, store, _, backlog, item, session = split_lab(tmp_path, answer=refined(old, new))
    before = count(store)
    with pytest.raises(ValueError, match="Guardar en Backlog") as stopped:
        backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    assert said in str(stopped.value) and count(store) == before
    assert backlog.get_item(item.item_id).status != BacklogItemStatus.ARCHIVED

    # Saving it is the decision. From then on the parts divide what was agreed.
    saved, _ = backlog.save_discovery_to_backlog(session.session_id)
    agreed = read_block(saved.details_md)[0]
    parts = [part(c.id, [c.id]) for c in agreed.criteria]
    _, children = backlog.apply_discovery_split(session.session_id, proposals=parts)
    for criterion, child in zip(agreed.criteria, children, strict=True):
        terms = read_block(child.details_md)[0]
        assert terms == replace(agreed, outcome=criterion.id, criteria=(criterion,))


def test_an_idea_does_not_replace_the_contract_of_the_chosen_phase(tmp_path):
    repo, cfg, store, _, discovery, backlog = _setup_services(tmp_path, [discovery_brief()])
    phase = backlog.create_item(
        repo_alias="demo", repo_path=repo, title="fase", kind=BacklogItemKind.PHASE, details_md=TWO
    )
    idea, _ = discovery.start_session(
        chat_id=1, repo_alias="demo", repo_path=repo, initial_idea="otra cosa", config=cfg
    )
    before = count(store)
    with pytest.raises(ValueError, match="Corrige la ficha de destino"):
        backlog.apply_discovery_split(
            idea.session_id, proposals=PARTS, phase_item_id=phase.item_id
        )
    assert count(store) == before


def test_discovery_can_add_to_the_item(tmp_path):
    more = "  - {id: CA-7, texto: se puede deshacer, prueba: visual-check}\n"
    extra = refined(CA_2, CA_2 + more)
    extra = extra.replace("prohibir: [src/claves.py]", "prohibir: [src/claves.py, src/otra.py]")
    _, _, _, backlog, _, session = split_lab(tmp_path, answer=extra)
    with pytest.raises(ValueError, match="CA-7"):
        backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    _, (child,) = backlog.apply_discovery_split(
        session.session_id, proposals=[part("a", ["CA-1", "CA-2", "CA-7"])]
    )
    assert read_block(child.details_md)[0].forbidden == ("src/claves.py", "src/otra.py")
    assert "opcionales: CA-3" in child.details_md


LONG = "".join(
    f"  - {{id: CA-{n}, texto: {'x' * 1850}, prueba: visual-check}}\n" for n in range(10, 20)
)


@pytest.mark.parametrize(
    ("details", "text", "named"),
    [
        (TWO.replace("version: 2", "version: 2\notro: x"), "", "otro"),
        (TWO.replace("id: CA-3", "id: CA-1"), "", "repetido"),
        (TWO, "```contrato\nversion: 2", "perdería su contrato"),
        (TWO.replace("decisiones:", LONG + "decisiones:"), "", "demasiado largo"),
    ],
)
def test_a_part_never_loses_its_contract_in_silence(tmp_path, details, text, named):
    _, store, _, backlog, _, session = split_lab(tmp_path, details)
    before = count(store)
    names = [c.id for c in terms.criteria] if (terms := read_block(details)[0]) else ["CA-1"]
    whole = part("a" * 1900, names, details_md=text)
    with pytest.raises(ValueError, match=named):
        backlog.apply_discovery_split(session.session_id, proposals=[whole])
    assert count(store) == before


# CA-15 ----------------------------------------------------------------------------------------


def test_parts_inherit_limits_and_questions_and_are_not_confirmed(tmp_path):
    cfg, store, _, backlog, _, session = split_lab(tmp_path)
    sneaky = replace(PARTS[0], details_md=ORDER)
    _, parts = backlog.apply_discovery_split(session.session_id, proposals=[sneaky, PARTS[1]])
    first, second = (read_block(p.details_md)[0] for p in parts)
    for terms in (first, second):
        assert terms.forbidden == ("src/claves.py",) and terms.dependencies == ("3.2a",)
        assert terms.open_questions == (QUESTION,)
    assert first.allowed == ("src/",) and "app.py" in second.allowed
    _, task = backlog.launch_item(parts[0].item_id, config=cfg)
    assert not load_contract(store.get_task(task.task_id).contract_json).confirmed


# CA-16 ----------------------------------------------------------------------------------------


def test_repeating_or_racing_a_split_does_not_duplicate_parts(tmp_path):
    cfg, store, discovery, backlog, _, session = split_lab(tmp_path)
    before, found, errors, gate = count(store), [], [], threading.Barrier(4)

    def split():
        gate.wait()
        try:
            _, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)
            found.append([p.item_id for p in parts])
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=split) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and all(ids == found[0] for ids in found) and count(store) == before + 2
    with pytest.raises(InvalidStateTransitionError):
        other = part("otra", ["CA-1", "CA-2"])
        backlog.apply_discovery_split(session.session_id, proposals=[other])
    with pytest.raises((InvalidStateTransitionError, ValueError)):
        discovery.confirm_session(session_id=session.session_id, config=cfg)
    assert store.list_tasks() == []


@pytest.mark.parametrize("change", [{"summary": "otro"}, {"priority": BacklogPriority.P0}])
def test_repeating_a_part_without_contract_compares_all_of_it(tmp_path, change):
    _, store, _, backlog, _, session = split_lab(tmp_path, "Ideas")
    backlog.apply_discovery_split(session.session_id, proposals=[part("a")])
    with pytest.raises(InvalidStateTransitionError, match="«a» ya existe"):
        backlog.apply_discovery_split(session.session_id, proposals=[part("a", **change)])


def test_criteria_written_as_prose_can_be_divided(tmp_path):
    prose = "- Criterio (CA-1): se  avisa\u00a0al guardar\n  - Vehículo: visual-check"
    _, _, _, backlog, _, session = split_lab(tmp_path, prose)
    _, (child,) = backlog.apply_discovery_split(
        session.session_id, proposals=[part("a", ["CA-1"])]
    )
    assert read_block(child.details_md)[0].criteria[0].text == "se avisa al guardar"


@pytest.mark.parametrize("kind", list(BacklogItemKind))
def test_repeating_a_title_with_other_content_is_rejected(tmp_path, kind):
    _, store, _, backlog, _, session = split_lab(tmp_path, kind=kind)
    backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    before = count(store)
    moved = [part("guardar", ["CA-1", "CA-2"]), part("atajo", ["CA-3"])]
    with pytest.raises(InvalidStateTransitionError, match="«guardar» ya existe"):
        backlog.apply_discovery_split(session.session_id, proposals=moved)
    assert count(store) == before
    if kind == BacklogItemKind.PHASE:  # The same parts plus another one only add that one.
        more = [*PARTS, part("más", ["CA-3"])]
        backlog.apply_discovery_split(session.session_id, proposals=more)
        assert count(store) == before + 1


def test_a_discarded_conversation_divides_nothing(tmp_path):
    _, store, discovery, backlog, _, session = split_lab(tmp_path)
    discovery.discard_session(session.session_id)
    before = count(store)
    with pytest.raises(InvalidStateTransitionError, match="descartada"):
        backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    assert count(store) == before


@pytest.mark.parametrize("kind", list(BacklogItemKind))
def test_a_conversation_that_changes_while_dividing_stops_it(tmp_path, monkeypatch, kind):
    _, store, _, backlog, item, session = split_lab(tmp_path, kind=kind)
    save, before = store.split_backlog_item, count(store)
    pending = [TWO.replace("prohibir: [src/claves.py]", "prohibir: [src/claves.py, src/nuevo.py]")]

    def race(*args, **kwargs):
        if pending:
            store.append_discovery_turn(
                session.session_id, "assistant", "nuevo", latest_brief=pending.pop()
            )
        return save(*args, **kwargs)

    monkeypatch.setattr(store, "split_backlog_item", race)
    with pytest.raises(InvalidStateTransitionError, match="conversación ha cambiado"):
        backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    assert count(store) == before and backlog.get_item(item.item_id).status == item.status
    # Dividing again starts from what the conversation says now.
    _, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    assert all("src/nuevo.py" in read_block(p.details_md)[0].forbidden for p in parts)


def test_a_failure_halfway_creates_nothing(tmp_path):
    _, store, _, backlog, item, session = split_lab(tmp_path)
    before = count(store)
    with store._connect() as conn:
        conn.execute(
            "CREATE TRIGGER boom BEFORE INSERT ON backlog_items WHEN NEW.title = 'avisar' "
            "BEGIN SELECT RAISE(ABORT, 'boom'); END;"
        )
    with pytest.raises(Exception, match="boom"):
        backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    assert count(store) == before
    assert backlog.get_item(item.item_id).status != BacklogItemStatus.ARCHIVED


def test_origin_survives_edits_and_another_split(tmp_path):
    cfg, store, _, backlog, item, session = split_lab(tmp_path)
    _, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    child = backlog.update_item(parts[0].item_id, details_md="**Encargo de origen:** `otro`")
    assert child.origin_key == item.item_id
    second, inner, _ = backlog.start_discovery_from_item(parts[1].item_id, config=cfg)
    _, (grandchild,) = backlog.apply_discovery_split(
        inner.session_id, proposals=[part("resto", ["CA-2"])]
    )
    assert grandchild.origin_key == item.item_id


def test_older_database_gains_the_origin(tmp_path):
    cfg, store, _, _, item, _ = split_lab(tmp_path)
    with store._connect() as conn:
        conn.execute("ALTER TABLE backlog_items DROP COLUMN origin_key")
    SqliteTaskStore(cfg.db_path).initialize()
    assert store.get_backlog_item(item.item_id).origin_key is None


# CA-17 ----------------------------------------------------------------------------------------


def test_report_adds_up_the_parts_and_says_what_is_unknown(tmp_path):
    cfg, store, _, backlog, item, session = split_lab(tmp_path)
    _, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    tasks = [
        backlog.launch_item(
            p.item_id, config=cfg, agreement=agree(p.title, cfg, item=p, confirm=False)
        )[1]
        for p in parts
    ]

    def report(*flags):
        args = ["evals-report", "--db", str(cfg.db_path), *flags]
        return CliRunner().invoke(app, args).output

    with store._connect() as conn:
        conn.execute("UPDATE tasks SET total_cost_usd = 1.5, total_output_tokens = 10")
        conn.execute(
            "UPDATE tasks SET verification_evidence_json = ? WHERE task_id = ?",
            (json.dumps({"risk_level": "low_risk"}), tasks[0].task_id),
        )
    (order,) = json.loads(report("--json"))["delivery"]["orders"]
    assert order["origin"] == item.item_id and len(order["parts"]) == 2
    talk = order["discovery"]  # What dividing cost belongs to the order too.
    assert talk["calls"] == 1 and talk["known_cost_usd"] > 0
    assert order["totals"]["known_cost_usd"] == 3 + talk["known_cost_usd"]
    assert not order["cost_complete"] and order["pending"] == 0
    assert order["risk"] == "low_risk" and order["risk_unknown"] == 1
    text = report()
    assert "tareas 2" in text and "riesgo bajo" in text
    assert "(1 sin evaluar)" in text and "(incompleto)" in text
    with store._connect() as conn:
        conn.execute(
            "UPDATE tasks SET verification_evidence_json = ? WHERE task_id = ?",
            (json.dumps({"risk_level": "high_risk"}), tasks[1].task_id),
        )
    (order,) = json.loads(report("--json"))["delivery"]["orders"]
    assert order["risk"] == "high_risk" and order["risk_unknown"] == 0


def test_order_usage_by_intervention_keeps_shared_discovery_apart(tmp_path):
    cfg, store, _, backlog, item, session = split_lab(tmp_path)
    _, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)
    tasks = [
        backlog.launch_item(
            p.item_id, config=cfg, agreement=agree(p.title, cfg, item=p, confirm=False)
        )[1]
        for p in parts
    ]
    with store._connect() as conn:
        conn.execute("UPDATE tasks SET total_cost_usd = 1.5, total_output_tokens = 10")
    result = CliRunner().invoke(app, ["evals-report", "--db", str(cfg.db_path), "--json"])
    assert result.exit_code == 0, result.output
    (order,) = json.loads(result.output)["delivery"]["orders"]
    usage = order["usage_by_intervention"]
    talk = order["discovery"]
    assert set(usage) == {
        "autonomous",
        "assisted",
        "rescued",
        "unknown",
        "undelivered",
        "shared",
    }
    shared = usage["shared"]
    assert shared["tasks"] == 0
    assert shared["totals"]["calls"] == talk["calls"]
    assert shared["totals"]["known_cost_usd"] == talk["known_cost_usd"]
    assert shared["cost_complete"] is True
    assert shared["cost_per_delivery_usd"] is None
    undelivered = usage["undelivered"]
    assert undelivered["tasks"] == len(tasks) == 2
    assert undelivered["totals"]["known_cost_usd"] == order["totals"]["known_cost_usd"] - talk[
        "known_cost_usd"
    ]
    assert undelivered["cost_complete"] is False
    assert undelivered["cost_per_delivery_usd"] is None
    for kind in ("autonomous", "assisted", "rescued", "unknown"):
        assert usage[kind]["tasks"] == 0
        assert usage[kind]["totals"]["calls"] == 0
        assert usage[kind]["totals"]["known_cost_usd"] is None
    for metric in ("calls", "input_tokens", "cached_tokens", "output_tokens", "duration_sec"):
        assert (
            sum(group["totals"][metric] for group in usage.values())
            == order["totals"][metric]
        )
    known = [
        group["totals"]["known_cost_usd"]
        for group in usage.values()
        if group["totals"]["known_cost_usd"] is not None
    ]
    assert sum(known) == order["totals"]["known_cost_usd"]
    text = CliRunner().invoke(app, ["evals-report", "--db", str(cfg.db_path)]).output
    assert "shared" in text and "undelivered" in text


def test_the_report_counts_the_parts_that_nobody_has_launched(tmp_path):
    cfg, store, _, backlog, item, session = split_lab(tmp_path)
    _, parts = backlog.apply_discovery_split(session.session_id, proposals=PARTS)

    def order():
        records = store.delivery_records(item.repo_path)
        return summarize_delivery(records, store.split_orders(item.repo_path))["orders"][0]

    assert (order()["parts"], order()["pending"]) == ([], 2) and order()["totals"]["calls"] == 1
    _, task = backlog.launch_item(parts[0].item_id, config=cfg)
    assert (order()["parts"], order()["pending"]) == ([task.task_id], 1)
    output = CliRunner().invoke(app, ["evals-report", "--db", str(cfg.db_path)]).output
    assert "sin lanzar 1" in output
    assert store.split_orders("/otro") == {}
    with store._connect() as conn:  # A database that nobody has migrated can still be read.
        conn.execute("ALTER TABLE backlog_items DROP COLUMN split_session_id")
    assert store.split_orders() == {}


def test_a_conversation_that_divides_two_phases_counts_in_both(tmp_path):
    cfg, store, discovery, backlog, first, session = split_lab(
        tmp_path, "Ideas", BacklogItemKind.PHASE
    )
    second = backlog.create_item(
        repo_alias="demo", repo_path=first.repo_path, title="otra", kind=BacklogItemKind.PHASE
    )
    for phase in (first, second):
        backlog.apply_discovery_split(
            session.session_id, proposals=[part("a")], phase_item_id=phase.item_id
        )
    found = store.split_orders()
    assert [len(talks) for talks, _ in found.values()] == [1, 1]
    assert {origin for _, origin in found} == {first.item_id, second.item_id}


def test_kband_applies_the_proposed_split(tmp_path):
    ctx, store, repo = _build_web_context(tmp_path)
    client = TestClient(create_web_app(ctx), headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    item = client.post(
        "/api/backlog", json={"repo_alias": "alpha", "title": "encargo", "details_md": TWO}
    ).json()["item"]
    talk = client.post(f"/api/backlog/{item['item_id']}/discuss", json={}).json()["session"]
    url = f"/api/discovery/sessions/{talk['session_id']}/apply-split"
    lost = client.post(url, json={"proposals": [{"title": "a", "criteria": ["CA-1"]}]})
    assert lost.status_code == 400 and "CA-2" in lost.json()["detail"]
    body = {"proposals": [{"title": "a", "criteria": ["CA-1", "CA-2"], "allowed": ["src/"]}]}
    first, again = client.post(url, json=body), client.post(url, json=body)
    assert first.status_code == 200, first.text
    assert [i["item_id"] for i in first.json()["items"]] == [
        i["item_id"] for i in again.json()["items"]
    ]
