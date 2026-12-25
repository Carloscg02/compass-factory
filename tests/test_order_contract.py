"""Spec 43. What was agreed when the order was launched holds until its delivery."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_backlog_discovery_integration import _setup_services
from test_review_breaker import AGREED, Lab, permissive
from test_telegram_decision_buttons import FakeTelegramClient
from typer.testing import CliRunner

from compass_factory.adapters.git_worktree import (
    inspect_worktree_diff,
    inspect_worktree_diff_details,
)
from compass_factory.adapters.notifiers import TelegramNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app
from compass_factory.core.contract import (
    TaskContract,
    awaits_open_decisions,
    build_contract,
    contract_rules,
    load_contract,
    outside_surfaces,
    protect_criteria,
    serialize_contract,
)
from compass_factory.core.criteria import parse_criteria_markdown
from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.discovery import build_discovery_prompt
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemStatus,
    BacklogSplitProposal,
    FactoryConfig,
    RunResult,
    RunStatus,
    StepRunInput,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    explain_risk_rule,
)

ORDER = f"""<!-- key: guardar-valor -->
**Requiere** 3.2a. **Entrada** `docs/leer.md`.

{AGREED}
**Decisiones:**
- usar un entero
"""


CONFIG = FactoryConfig(
    db_path=Path("factory.db"),
    worktree_base_dir=Path("worktrees"),
    brain_path=None,
    commands=VerificationCommands("suite", "N/A", "N/A", "N/A"),
)


def contract(text: str = ORDER, **kwargs) -> TaskContract:
    return build_contract("encargo", text, CONFIG, **{"source": "brief", **kwargs})


def frozen(lab_or_store, task_id: str) -> TaskContract:
    store = getattr(lab_or_store, "store", lab_or_store)
    return load_contract(store.get_task(task_id).contract_json)


# CA-1 -----------------------------------------------------------------------------------------


def test_contract_keeps_every_agreed_term():
    agreed = contract()
    assert agreed.confirmed and not agreed.gaps
    assert agreed.key == "guardar-valor"
    assert agreed.outcome == "la aplicación guarda el valor nuevo."
    assert [c.id for c in agreed.criteria] == ["CA-1"]
    assert agreed.decisions == ("usar un entero",)
    assert agreed.open_decisions == ()
    assert "app.py" in agreed.surfaces and "docs/leer.md" not in agreed.surfaces
    assert agreed.dependencies == ("3.2a.",)
    assert agreed.delivery and agreed.version == 1
    assert load_contract(serialize_contract(agreed)) == agreed


@pytest.mark.parametrize("raw", [None, "", "{", "[]", '{"version": 2}', '{"version": 1}'])
def test_missing_or_unreadable_contract_grants_nothing(raw):
    assert load_contract(raw) is None
    assert load_contract(serialize_contract(replace(contract(), version=2))) is None
    assert contract_rules(None, ["app.py"], autonomous=True) == ("contract:assisted",)


def test_no_stage_changes_the_frozen_contract(tmp_path):
    lab = Lab(tmp_path, checks=[1])
    lab.start(brief=ORDER)
    before = lab.store.get_task(lab.task_id)
    assert before.status == TaskStatus.COMPLETED
    task = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg, context_brief=ORDER)
    assert task.contract_json == before.contract_json


def test_older_database_gains_the_column_and_its_tasks_stay_assisted(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=ORDER)
    with lab.store._connect() as conn:
        conn.execute("ALTER TABLE tasks DROP COLUMN contract_json")
    store = SqliteTaskStore(lab.cfg.db_path)
    store.initialize()
    assert store.get_task(lab.task_id).contract_json is None


# CA-2 -----------------------------------------------------------------------------------------


def test_every_channel_freezes_the_same_contract(tmp_path):
    brief = f"---DISCOVERY_BRIEF---\nTitle: encargo\n{AGREED}---END_DISCOVERY_BRIEF---"
    digests, keys = set(), set()
    for channel in ("discovery", "item", "active-session", "file"):
        root = tmp_path / channel
        root.mkdir()
        repo, cfg, store, _, discovery, backlog = _setup_services(root, [brief])
        item = backlog.create_item(
            repo_alias="demo", repo_path=repo, title="encargo", details_md=ORDER
        )
        store.update_backlog_item(item.item_id, source_key="guardar-valor")
        if channel in {"discovery", "active-session"}:
            _, session, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
        if channel == "discovery":
            _, task = discovery.confirm_session(session_id=session.session_id, config=cfg)
        elif channel == "file":
            task = discovery._orchestrator.enqueue_task(repo, "encargo", cfg, context_brief=ORDER)
        else:
            _, task = backlog.launch_item(item.item_id, config=cfg)
        agreed = frozen(store, task.task_id)
        assert agreed.confirmed, agreed.gaps
        digests.add(agreed.digest)
        keys.add(agreed.key)
    assert len(digests) == 1 and keys == {"guardar-valor"}


def test_terms_agreed_during_discovery_complete_the_item(tmp_path):
    brief = f"---DISCOVERY_BRIEF---\nTitle: encargo\n{AGREED}---END_DISCOVERY_BRIEF---"
    repo, cfg, store, _, discovery, backlog = _setup_services(tmp_path, [brief])
    item = backlog.create_item(
        repo_alias="demo", repo_path=repo, title="encargo", details_md="**Decisiones:** usar JSON"
    )
    assert not backlog.preview_contract(item, cfg).confirmed
    item, session, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    assert backlog.preview_contract(item, cfg).confirmed
    _, task = discovery.confirm_session(session_id=session.session_id, config=cfg)
    agreed = frozen(store, task.task_id)
    assert agreed.confirmed and agreed.decisions == ("usar JSON",)


def test_digest_notices_every_agreed_term():
    changed = [
        ORDER.replace("guarda el valor nuevo", "guarda otro valor"),
        ORDER.replace("el valor guardado cambia", "el valor casi cambia"),
        ORDER.replace("Esencial: sí", "Esencial: no"),
        ORDER.replace("`app.py`, ", ""),
        ORDER.replace("usar un entero", "usar texto"),
        ORDER.replace("Por decidir:** ninguna", "Por decidir:** el color"),
    ]
    assert len({contract(text).digest for text in (ORDER, *changed)}) == 7


# CA-3 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "gap"),
    [
        ("", "resultado esperado"),
        (ORDER.replace("Resultado esperado", "Nota"), "resultado esperado"),
        (ORDER.replace("Esencial: sí", "Esencial: no"), "criterio esencial"),
        (ORDER.replace("Superficies permitidas", "Archivos"), "superficies"),
        (ORDER.replace("Por decidir:** ninguna", "Por decidir:** el color"), "decisiones abiertas"),
        (ORDER.replace("`app.py`", "`../fuera`"), "../fuera"),
        (ORDER.replace("`app.py`", "`/etc/hosts`"), "/etc/hosts"),
        (ORDER.replace("`app.py`", "`**`"), "**"),
        (ORDER.replace("`app.py`", "`.`"), "Superficie no válida"),
    ],
)
def test_incomplete_contract_explains_the_gap(text, gap):
    agreed = contract(text)
    assert not agreed.confirmed
    assert any(gap in line for line in agreed.gaps), agreed.gaps


def test_an_issue_never_confirms_even_with_every_term():
    agreed = contract(source="issue")
    assert not agreed.gaps and not agreed.confirmed


@pytest.mark.parametrize("brief", [None, "Cambia el valor", ORDER])
def test_only_a_complete_contract_merges_automatically(tmp_path, monkeypatch, brief):
    lab = Lab(tmp_path)
    start = lab.start
    seen = permissive(lab, monkeypatch)
    task = start(brief=brief)
    complete = brief == ORDER
    assert task.status == TaskStatus.COMPLETED
    assert seen == [complete]
    evidence = deserialize_verification_evidence(
        lab.store.get_task(lab.task_id).verification_evidence_json
    )
    assert ("contract:assisted" in evidence.triggered_risk_rules) is not complete


def test_an_issue_is_never_merged_alone_even_with_every_term(tmp_path, monkeypatch):
    lab = Lab(tmp_path)
    seen = permissive(lab, monkeypatch)
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "encargo", lab.cfg, context_brief=ORDER, source_issue_number=7
    ).task_id
    assert lab.go().status == TaskStatus.COMPLETED
    assert not frozen(lab, lab.task_id).gaps and seen == [False]


@pytest.mark.parametrize("brief", ["Cambia el valor", ORDER])
def test_retrying_only_the_delivery_keeps_the_same_rule(tmp_path, monkeypatch, brief):
    lab = Lab(tmp_path)
    start = lab.start
    seen = permissive(lab, monkeypatch)
    deliver = lab.orch._finalize_completed

    def undelivered(task_id, *args, **kwargs):
        monkeypatch.setattr(lab.orch, "_finalize_completed", deliver)
        return lab.orch._fail_task(
            task_id, current_stage="risk_gate", error="PR delivery failed: push rejected"
        )

    monkeypatch.setattr(lab.orch, "_finalize_completed", undelivered)
    start(brief=brief)
    lab.orch.retry_task(lab.task_id, target_stage="delivery", config=lab.cfg)
    lab.go()
    assert seen == [brief == ORDER]


def test_assisted_work_is_not_interrupted_when_nothing_merges_alone(tmp_path):
    assert Lab(tmp_path).start(brief="Cambia el valor").status == TaskStatus.COMPLETED


# CA-4 -----------------------------------------------------------------------------------------

WEAKER = {
    "reworded": "- Criterio (CA-1): el valor puede cambiar\n"
    "  Vehículo: new-seam-test (tests/test_app.py)\n  Esencial: sí\n",
    "optional": "- Criterio (CA-1): el valor guardado cambia\n"
    "  Vehículo: new-seam-test (tests/test_app.py)\n  Esencial: no\n",
    "manual": "- Criterio (CA-1): el valor guardado cambia\n"
    "  Vehículo: manual-only\n  Esencial: sí\n",
    "dropped": "- Criterio (CA-9): otra cosa\n"
    "  Vehículo: new-seam-test (tests/test_app.py)\n  Esencial: sí\n",
}


@pytest.mark.parametrize("workflow", ["sdd", "odd"])
@pytest.mark.parametrize("plan", WEAKER)
def test_plan_cannot_weaken_an_agreed_criterion(tmp_path, workflow, plan):
    lab = Lab(tmp_path)
    lab.orch._workflow_loader = FileWorkflowLoader()
    agent, planning = lab.run, {"sdd": "spec", "odd": "explore"}[workflow]

    def run(req):
        result = agent(req)
        stage = lab.calls[-1]
        if stage == planning:
            return RunResult(
                status=RunStatus.SUCCESS, exit_code=0,
                output=f"SPEC_DECISION: PROCEED\n## Criterios de Aceptación\n{WEAKER[plan]}",
            )
        if stage == "implement":
            (req.workspace_dir / "app.py").write_text("VALUE = 9\n")
        if stage == "review":
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return result

    lab.run = run
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "encargo", lab.cfg, context_brief=ORDER, workflow_name=workflow
    ).task_id
    lab.go()
    task = lab.store.get_task(lab.task_id)
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    kept = next(c for c in evidence.criteria.criteria if c.id == "CA-1")
    assert kept.criterion == "el valor guardado cambia"
    assert kept.essential and kept.vehicle_kind.value == "new-seam-test"
    restored = [s for s in lab.store.list_step_runs(lab.task_id) if s.status == "restored"]
    # A plan that does not mention it changes nothing, so there is nothing to report.
    assert bool(restored) is (plan != "dropped")
    assert all("CA-1" in step.summary for step in restored)


def test_criterion_known_only_to_the_contract_reaches_the_plan(tmp_path):
    kept, restored = protect_criteria(contract(), parse_criteria_markdown(WEAKER["dropped"]))
    assert {c.id for c in kept.criteria} == {"CA-1", "CA-9"} and restored == ("CA-1",)


@pytest.mark.parametrize("vehicle", ["visual-check", "manual-only", "invariant:otro"])
def test_automatic_proof_cannot_become_a_look_or_another_invariant(vehicle):
    text = ORDER.replace("new-seam-test (tests/test_app.py)", "invariant:saldo")
    agreed = contract(text, invariants=("saldo", "otro"))
    plan = parse_criteria_markdown(
        text.replace("invariant:saldo", vehicle), available_invariants=("saldo", "otro")
    )
    kept, restored = protect_criteria(agreed, plan)
    assert restored == ("CA-1",) and kept.criteria[0].invariant_id == "saldo"
    plan = parse_criteria_markdown(ORDER.replace("new-seam-test (tests/test_app.py)", vehicle))
    kept, _ = protect_criteria(contract(), plan)
    assert vehicle.startswith("invariant") or kept.criteria[0].target == "tests/test_app.py"


def test_plan_may_choose_a_better_test_without_being_corrected():
    plan = parse_criteria_markdown(
        "- Criterio (CA-1): el valor guardado cambia\n"
        "  Vehículo: existing-test (tests/test_otro.py)\n  Esencial: sí\n",
        source_stage="spec",
    )
    kept, restored = protect_criteria(contract(), plan)
    assert restored == ()
    assert kept.criteria[0].target == "tests/test_otro.py"


# CA-5 -----------------------------------------------------------------------------------------


def test_only_declared_surfaces_and_process_files_are_authorized():
    changed = [
        "app.py", "src/a/b.py", "app.pyc", "srcx/a.py", "specs/1/spec.md",
        "docs/brain/handoff.md", "docs/brain/architecture.md", "docs/brain/decisions/0001.md",
    ]
    assert outside_surfaces(contract(), changed) == (
        "app.pyc", "docs/brain/architecture.md", "docs/brain/decisions/0001.md", "srcx/a.py",
    )


BOUNDARY = "`test_feature.py`\n"


@pytest.mark.parametrize(
    "text",
    [
        "**No tocar:** `core/auth.py`",
        "**Superficies prohibidas**: `core/auth.py`",
        "\nHoy `core/auth.py` lo hace a mano y no se toca.",
        "\n- `core/auth.py`",
        "<!-- antes\n**Superficies permitidas:** `core/auth.py` -->",
        "> **Superficies permitidas:** `core/auth.py`",
        "~~~\n**Superficies permitidas:** `core/auth.py`\n~~~",
    ],
)
def test_a_mentioned_path_is_not_a_permission(text):
    agreed = contract(ORDER.replace(BOUNDARY, f"{BOUNDARY}{text}\n"))
    assert agreed.confirmed, agreed.gaps
    assert agreed.surfaces == contract().surfaces


@pytest.mark.parametrize(
    "text",
    [
        "`app.py`, nunca `core/auth.py`",
        "todo menos `core/a.py`",
        "`app.py` No tocar `core/a.py`",
        "> `core/a.py`",
    ],
)
def test_surfaces_with_other_words_are_reported_and_grant_nothing(text):
    agreed = contract(ORDER.replace(BOUNDARY, f"{BOUNDARY}{text}\n"))
    assert not agreed.confirmed and text in " ".join(agreed.gaps)
    assert agreed.surfaces == contract().surfaces


@pytest.mark.parametrize(
    "text",
    [
        "## Superficies permitidas\n\n`app.py` y `src/`.\n\n## Otra\n`no.py`",
        "**Superficies permitidas:**\n\n- `app.py`\n\n- `src/`\n\nTexto con `no.py`.",
        "Superficies permitidas: app.py, src/",
    ],
)
def test_usual_ways_to_write_surfaces_still_work(text):
    assert contract(text).surfaces == ("app.py", "src/")


@pytest.mark.parametrize(
    "start",
    [
        "## Superficies permitidas\n\n- `app.py`",
        "**Superficies permitidas:**\n- `app.py`",
        "Superficies permitidas: app.py",
    ],
)
@pytest.mark.parametrize("gap", ["\n", "\n\n"])
@pytest.mark.parametrize(
    "word",
    ["Excluidas:", "Nunca:", "- Excepto:", "No se toca:", "**No tocar:**", "### Prohibidas",
     "> No:", "| no |", "Excluidas"],
)
@pytest.mark.parametrize("path", ["\n- `extra.py`", "\n\n- `extra.py`", "\n  - extra.py"])
def test_nothing_after_an_unknown_word_is_granted(start, gap, word, path):
    text = ORDER.split("**Superficies permitidas:**")[0]
    assert "extra.py" not in contract(f"{text}\n{start}{gap}{word}{path}\n").surfaces


@pytest.mark.parametrize("text", ["No tocar: `extra.py`", "Excluidas:\n- `extra.py`"])
def test_a_forbidden_path_is_not_merged_alone(tmp_path, monkeypatch, text):
    lab = Lab(tmp_path)
    start = lab.start
    permissive(lab, monkeypatch)
    agent = lab.run

    def run(req):
        result = agent(req)
        if lab.calls[-1] == "build":
            (req.workspace_dir / "extra.py").write_text("X = 1\n")
        return result

    lab.run = run
    brief = ORDER.replace(BOUNDARY, f"{BOUNDARY}{text}\n")
    assert start(brief=brief).status == TaskStatus.AWAITING_APPROVAL


@pytest.mark.parametrize("target", ["/etc", "missing", "app.py"])
def test_a_new_link_counts_as_a_changed_file(tmp_path, target):
    lab = Lab(tmp_path)
    (lab.repo / "link").symlink_to(target)
    changed, added, _ = inspect_worktree_diff(lab.repo)
    assert "link" in changed and added == 1
    assert "link" in {d.path for d in inspect_worktree_diff_details(lab.repo)}


def test_an_explicit_delivery_target_needs_a_person():
    agreed = contract(ORDER + "\n**Destino de entrega:** solo PR, sin fusionar\n")
    assert not agreed.confirmed and "sin fusionar" in agreed.delivery
    assert any("destino" in gap for gap in agreed.gaps)


@pytest.mark.parametrize("autonomous", [True, False])
def test_change_outside_the_agreed_surfaces_waits_for_a_person(tmp_path, autonomous):
    lab = Lab(tmp_path)
    lab.cfg = replace(
        lab.cfg, risk_policy=replace(lab.cfg.risk_policy, auto_merge_low_risk=autonomous)
    )
    agent = lab.run

    def run(req):
        result = agent(req)
        if lab.calls[-1] == "spec":
            return replace(
                result,
                output="SPEC_DECISION: PROCEED\n**Superficies permitidas:** `extra.py`\n",
            )
        if lab.calls[-1] == "build":
            (req.workspace_dir / "extra.py").write_text("X = 1\n")
        return result

    lab.run = run
    task = lab.start(brief=ORDER)
    assert task.status == TaskStatus.AWAITING_APPROVAL
    evidence = deserialize_verification_evidence(
        lab.store.get_task(lab.task_id).verification_evidence_json
    )
    assert "contract:outside-scope:extra.py" in evidence.triggered_risk_rules
    assert "extra.py" in explain_risk_rule("contract:outside-scope:extra.py").explanation


# CA-6 -----------------------------------------------------------------------------------------


def test_well_defined_order_reaches_the_builder_without_questions(tmp_path):
    lab = Lab(tmp_path)
    assert lab.start(brief=ORDER).status == TaskStatus.COMPLETED
    assert lab.calls[:2] == ["spec", "build"]
    assert "Frozen order contract" in lab.prompts["build"][0]


UNDECIDED = ORDER.replace("Por decidir:** ninguna", "Por decidir:** ¿se guarda el historial?")


def test_open_decision_is_answered_once_before_paying_for_a_build(tmp_path):
    lab = Lab(tmp_path)
    task = lab.start(brief=UNDECIDED)
    assert task.status == TaskStatus.AWAITING_APPROVAL and lab.calls == ["spec"]
    assert "¿se guarda el historial?" in task.pending_decision_json
    assert "¿se guarda el historial?" in lab.events[-1].message
    lab.reopen()
    lab.orch.approve_task(lab.task_id, note="sin historial", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    assert lab.calls.count("spec") == 1
    assert "sin historial" in lab.prompts["build"][0]


@pytest.mark.parametrize("none", ["ninguna por ahora", "no", "(ninguna)", "ninguna\n\nOtra cosa."])
def test_nothing_open_is_not_a_question(none):
    assert contract(ORDER.replace("decidir:** ninguna", f"decidir:** {none}")).confirmed


QUESTION = "¿CSV o JSON?"


@pytest.mark.parametrize("title", ["**Por decidir:**", "## Por decidir\n", "Por decidir:"])
@pytest.mark.parametrize(
    "body",
    [
        f"\n**Formato:** {QUESTION}",
        f"\n\n**Formato:** {QUESTION}",
        f"\n> {QUESTION}",
        f"\n\n{QUESTION}",
        f" lo siguiente:\n\n- {QUESTION}",
        f"\nUn párrafo.\n\nOtro.\n\n{QUESTION}",
        f"\n```\n{QUESTION}\n```",
        f"\n#### Detalle\n{QUESTION}",
        f"\n- Resumen: {QUESTION}",
    ],
)
def test_an_open_question_is_never_lost(title, body):
    text = ORDER.replace("**Por decidir:** ninguna\n", "")
    agreed = contract(f"{text}\n{title}{body}\n")
    assert not agreed.confirmed
    assert any(QUESTION in question for question in agreed.open_decisions)


def test_a_question_in_the_title_counts_and_an_empty_section_is_a_gap():
    text = ORDER.replace("**Por decidir:** ninguna\n", "")
    assert contract(f"{text}\n## Por decidir {QUESTION}\n").open_decisions
    assert "vacío" in " ".join(contract(f"{text}\n**Por decidir:**\n").gaps)


def test_an_unclosed_comment_does_not_hide_the_rest():
    text = ORDER.replace("**Por decidir:** ninguna\n", "")
    text = f"{text}\nUsa `<!--` al empezar.\n\n**Por decidir:** {QUESTION}\n<!-- fin -->\n"
    assert contract(text).open_decisions == (QUESTION,)


def test_a_commented_criterion_is_not_agreed():
    extra = "- Criterio (CA-9): oculto\n  Vehículo: new-seam-test (tests/test_x.py)\n  Esencial: sí"
    assert contract(f"{ORDER}\n<!--\n{extra}\n-->\n").criteria == contract().criteria


def test_telegram_does_not_offer_to_approve_without_answering(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=UNDECIDED)
    client = FakeTelegramClient()
    TelegramNotifier(client, chat_ids=(1,)).notify(lab.events[-1])
    sent = client.sent_messages[0]
    actions = [b.callback_data.split(":")[0] for row in sent["inline_keyboard"] for b in row]
    assert actions == ["feedback", "cancel"]


def test_answer_reaches_every_agent_without_agreed_criteria(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief="Cambia el valor.\n\n**Por decidir:** ¿se guarda el historial?")
    lab.orch.approve_task(lab.task_id, note="sin historial", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    for stage in ("build", "code_audit"):
        assert "sin historial" in lab.prompts[stage][0]


def test_plan_and_order_ask_together_and_only_once(tmp_path):
    lab = Lab(tmp_path)
    agent = lab.run

    def run(req):
        result = agent(req)
        if lab.calls == ["spec"]:
            return replace(
                result,
                output="SPEC_DECISION: NEEDS_HUMAN_DECISION\n---HUMAN_DECISION---\n"
                "¿Qué formato?\n1. CSV\n2. JSON\n---END_HUMAN_DECISION---",
            )
        return result

    lab.run = run
    task = lab.start(brief=UNDECIDED)
    assert "do not raise it again" in lab.prompts["spec"][0]
    for text in ("¿se guarda el historial?", "¿Qué formato?", "2. JSON"):
        assert text in lab.events[-1].message and text in task.pending_decision_json
    lab.orch.approve_task(lab.task_id, note="JSON y sin historial", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    assert lab.calls.count("spec") == 2  # The plan stopped halfway and continues once.
    for stage, call in (("spec", 1), ("build", 0)):
        assert "JSON y sin historial" in lab.prompts[stage][call]


def test_plan_question_without_options_continues_with_the_written_answer(tmp_path):
    lab = Lab(tmp_path)
    agent = lab.run

    def run(req):
        result = agent(req)
        if lab.calls == ["spec"]:
            return replace(
                result,
                output="SPEC_DECISION: NEEDS_HUMAN_DECISION\n---HUMAN_DECISION---\n"
                "¿Qué formato?\n---END_HUMAN_DECISION---",
            )
        return result

    lab.run = run
    lab.start(brief=ORDER)
    with pytest.raises(ValueError, match="Falta tu respuesta"):
        lab.orch.approve_task(lab.task_id, config=lab.cfg)
    lab.orch.approve_task(lab.task_id, note="JSON", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    assert "JSON" in lab.prompts["spec"][1] and lab.calls.count("spec") == 2


@pytest.mark.parametrize("note", [None, "", "  "])
def test_approving_without_an_answer_does_not_choose(tmp_path, note):
    lab = Lab(tmp_path)
    lab.start(brief=UNDECIDED)
    with pytest.raises(ValueError, match="Falta tu respuesta"):
        lab.orch.approve_task(lab.task_id, note=note, config=lab.cfg)
    assert lab.store.get_task(lab.task_id).status == TaskStatus.AWAITING_APPROVAL


def test_reply_to_something_else_is_not_an_answer(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=UNDECIDED)
    lab.orch.cancel_task(lab.task_id, reason="luego")
    lab.store.record_step_run(
        lab.task_id,
        StepRunInput(
            stage_id="spec", runner="human_governance", status="approved", summary="más saldo"
        ),
    )
    steps = lab.store.list_step_runs(lab.task_id)
    assert awaits_open_decisions(contract(UNDECIDED), steps)


def test_build_first_workflow_cannot_ask_and_stays_assisted(tmp_path, monkeypatch):
    lab = Lab(tmp_path)
    start = lab.start
    seen = permissive(lab, monkeypatch)
    lab.cfg = replace(
        lab.cfg,
        stages=tuple(
            replace(s, on_escalate_goto=None) for s in lab.cfg.stages if s.id != "spec"
        ),
    )
    assert start(brief=UNDECIDED).status == TaskStatus.COMPLETED
    assert seen == [False]


def test_retry_without_an_answer_asks_again(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=UNDECIDED)
    lab.orch.cancel_task(lab.task_id, reason="luego")
    lab.orch.retry_task(lab.task_id, target_stage="spec", config=lab.cfg)
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert "build" not in lab.calls


def test_unanswered_decision_cannot_be_skipped_by_retrying_the_build(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=UNDECIDED)
    lab.orch.cancel_task(lab.task_id, reason="luego")
    lab.orch.retry_task(lab.task_id, target_stage="build", config=lab.cfg)
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    assert "build" not in lab.calls


# CA-7 -----------------------------------------------------------------------------------------


def test_changed_item_is_shown_and_never_replaces_the_frozen_order(tmp_path):
    repo, cfg, store, _, _, backlog = _setup_services(tmp_path, [])
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo", details_md=ORDER)
    _, task = backlog.launch_item(item.item_id, config=cfg)
    orch = backlog._orchestrator
    assert orch.order_change(store.get_task(task.task_id)) is None
    backlog.update_item(item.item_id, details_md=ORDER.replace("un entero", "texto"))
    task = store.get_task(task.task_id)
    change = orch.order_change(task)
    assert "-- usar un entero" in change and "+- usar texto" in change
    assert "usar un entero" in task.context_brief
    assert load_contract(task.contract_json).decisions == ("usar un entero",)


# CA-8 -----------------------------------------------------------------------------------------


def part(title: str, text: str = "") -> BacklogSplitProposal:
    return BacklogSplitProposal(title=title, details_md=text)


def split_lab(tmp_path, details: str = ORDER):
    repo, cfg, store, runner, discovery, backlog = _setup_services(tmp_path, ["listo"])
    phase = backlog.create_item(
        repo_alias="demo", repo_path=repo, title="fase", kind=BacklogItemKind.PHASE
    )
    item = backlog.create_item(
        repo_alias="demo", repo_path=repo, title="encargo", details_md=details,
        parent_id=phase.item_id,
    )
    _, session, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    return cfg, store, discovery, backlog, item, session


def test_discovery_splits_by_result_and_keeps_inseparable_changes_together(tmp_path):
    prompt = build_discovery_prompt(tmp_path, "idea", (), "hola")
    assert "Never split by file" in prompt.replace("\n", " ")
    assert "**Superficies permitidas:**" in prompt and "**Por decidir:**" in prompt


def test_single_item_splits_into_siblings_and_leaves_the_queue(tmp_path):
    cfg, store, discovery, backlog, item, session = split_lab(tmp_path)
    origin, parts = backlog.apply_discovery_split(
        session.session_id, proposals=[part("política", AGREED), part("canales", "Avisos")]
    )
    assert origin.status == BacklogItemStatus.ARCHIVED
    assert [p.parent_id for p in parts] == [item.parent_id] * 2
    assert all(f"`{item.item_id}`" in p.details_md for p in parts)
    with pytest.raises(InvalidStateTransitionError):
        backlog.apply_discovery_split(session.session_id, proposals=[part("otra", AGREED)])
    with pytest.raises((InvalidStateTransitionError, ValueError)):
        discovery.confirm_session(session_id=session.session_id, config=cfg)
    assert store.list_tasks() == []


def test_split_that_loses_an_essential_criterion_changes_nothing(tmp_path):
    _, store, _, backlog, item, session = split_lab(tmp_path)
    before = len(store.list_backlog_items(include_archived=True))
    with pytest.raises(ValueError, match="título"):
        backlog.apply_discovery_split(
            session.session_id, proposals=[part("a", AGREED), part(" ", "")]
        )
    for lost in ("", AGREED.replace("el valor guardado cambia", "otra cosa")):
        with pytest.raises(ValueError, match="CA-1"):
            backlog.apply_discovery_split(session.session_id, proposals=[part("a", lost)])
    assert len(store.list_backlog_items(include_archived=True)) == before
    assert backlog.get_item(item.item_id).status != BacklogItemStatus.ARCHIVED


def test_split_names_a_criterion_that_cannot_be_compared(tmp_path):
    broken = f"{ORDER}\n- Criterio (CA-2): se avisa\n  Esencial: sí\n"
    _, _, _, backlog, item, session = split_lab(tmp_path, broken)
    with pytest.raises(ValueError, match="CA-2"):
        backlog.apply_discovery_split(session.session_id, proposals=[part("a", AGREED)])
    assert backlog.get_item(item.item_id).status != BacklogItemStatus.ARCHIVED


@pytest.mark.parametrize("silent", ["", "**Por decidir:**\n"])
def test_open_decision_is_not_lost_by_omission(tmp_path, silent):
    text = AGREED.replace("**Por decidir:** ninguna\n", silent)
    refined = contract(UNDECIDED, refined=text)
    assert refined.open_decisions == ("¿se guarda el historial?",)
    _, _, _, backlog, _, session = split_lab(tmp_path, UNDECIDED)
    _, parts = backlog.apply_discovery_split(
        session.session_id, proposals=[part("a", text), part("b", AGREED)]
    )
    opened = [contract(p.details_md).open_decisions for p in parts]
    assert opened == [("¿se guarda el historial?",), ()]


# CA-9 -----------------------------------------------------------------------------------------


def test_report_adds_up_the_parts_of_an_order(tmp_path):
    cfg, store, _, backlog, item, session = split_lab(tmp_path)
    _, parts = backlog.apply_discovery_split(
        session.session_id, proposals=[part("a", AGREED), part("b", "**Encargo de origen:** `x`")]
    )
    tasks = [backlog.launch_item(p.item_id, config=cfg)[1] for p in parts]
    assert [frozen(store, t.task_id).origin for t in tasks] == [item.item_id] * 2
    with store._connect() as conn:
        conn.execute("UPDATE tasks SET total_cost_usd = 1.5, total_output_tokens = 10")
        for task, risk in zip(tasks, ("low_risk", "high_risk"), strict=True):
            conn.execute(
                "UPDATE tasks SET verification_evidence_json = ? WHERE task_id = ?",
                (json.dumps({"risk_level": risk}), task.task_id),
            )
    result = CliRunner().invoke(app, ["evals-report", "--db", str(cfg.db_path), "--json"])
    (order,) = json.loads(result.output)["delivery"]["orders"]
    assert order["origin"] == item.item_id and len(order["parts"]) == 2
    assert order["totals"]["known_cost_usd"] == 3 and order["risk"] == "high_risk"
    text = CliRunner().invoke(app, ["evals-report", "--db", str(cfg.db_path)]).output
    assert "2 partes" in text


@pytest.mark.parametrize("fake", ["Encargo de origen: otro", "## Encargo de origen\n\n`otro`"])
def test_proposal_cannot_change_its_origin(tmp_path, fake):
    _, _, _, backlog, item, session = split_lab(tmp_path)
    _, (child,) = backlog.apply_discovery_split(
        session.session_id, proposals=[part("a", f"{AGREED}\n{fake}\n")]
    )
    assert contract(child.details_md).origin == item.item_id


def test_splitting_a_part_keeps_the_first_order(tmp_path):
    details = f"{ORDER}\n**Encargo de origen:** `raiz`\n"
    _, _, _, backlog, _, session = split_lab(tmp_path, details)
    _, (child,) = backlog.apply_discovery_split(session.session_id, proposals=[part("a", AGREED)])
    assert contract(child.details_md).origin == "raiz"


def test_contract_notes_are_not_counted_as_paid_calls(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=ORDER)
    paid = summarize_usage(lab.store.list_step_runs(lab.task_id))["calls"]
    for status in ("restored", "open_decisions"):
        lab.store.record_step_run(
            lab.task_id, StepRunInput(stage_id="spec", runner="order_contract", status=status)
        )
    assert summarize_usage(lab.store.list_step_runs(lab.task_id))["calls"] == paid
