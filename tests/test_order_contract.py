"""Spec 43. What a person confirmed when launching holds until the delivery."""

import json
import subprocess
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from order_contract_support import TERMS, agree
from test_backlog_discovery_integration import _setup_services
from test_review_breaker import STAGES, Lab, permissive
from test_telegram_decision_buttons import FakeTelegramClient

from compass_factory.adapters.git_worktree import (
    inspect_worktree_diff,
    inspect_worktree_diff_details,
)
from compass_factory.adapters.notifiers import TelegramNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.backlog import BacklogService
from compass_factory.core.contract import (
    CONTRACT_TEMPLATE,
    ContractConflictError,
    ContractFormatError,
    ContractIncompleteError,
    EffectiveContract,
    TaskContract,
    contract_rules,
    draft_contract,
    dump_terms,
    effective_contract,
    find_errors,
    find_gaps,
    format_contract,
    format_missing_terms,
    load_contract,
    parse_terms,
    protect_criteria,
    read_block,
    seal,
    serialize_contract,
    source_revision,
)
from compass_factory.core.criteria import VerificationVehicleKind, parse_criteria_markdown
from compass_factory.core.delivery_report import summarize_delivery
from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.discovery import build_discovery_prompt, parse_discovery_response_full
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.merge_governance import MergeAuthorizationError
from compass_factory.core.models import (
    DeliveryConfig,
    FactoryConfig,
    GovernanceConfig,
    PrDeliveryResult,
    RunResult,
    RunStatus,
    StepRunInput,
    StepRunRecord,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    explain_risk_rule,
)
from compass_factory.ports.pr_delivery import PrDeliveryError

# The limits act alone here. Spec 44 covers the same changes when there is an auditor.
UNAUDITED = tuple(stage for stage in STAGES if stage.id != "code_audit")
ORDER = f"""<!-- key: guardar-valor -->
Hay que guardar el valor. **Entrada** `docs/leer.md`.

{TERMS}
"""
QUESTION = "¿se guarda el historial?"
UNDECIDED = ORDER.replace("respuesta: un entero", f'respuesta: ""\n  - pregunta: "{QUESTION}"')

CONFIG = FactoryConfig(
    db_path=Path("factory.db"),
    worktree_base_dir=Path("worktrees"),
    brain_path=None,
    commands=VerificationCommands("suite", "N/A", "N/A", "N/A"),
)


def draft(text: str = ORDER, **kwargs) -> TaskContract:
    return draft_contract("encargo", text, CONFIG, **kwargs)


def sealed(text: str = ORDER) -> TaskContract:
    agreement = agree("encargo", CONFIG, brief=text)
    return seal(draft(text), agreement, source_revision(text, None, None), at="2026-01-01")


def frozen(lab_or_store, task_id: str) -> TaskContract:
    store = getattr(lab_or_store, "store", lab_or_store)
    return load_contract(store.get_task(task_id).contract_json)


def rules_of(lab) -> tuple[str, ...]:
    task = lab.store.get_task(lab.task_id)
    return deserialize_verification_evidence(task.verification_evidence_json).triggered_risk_rules


def also_writes(lab, name: str) -> None:
    agent = lab.run

    def run(req):
        result = agent(req)
        if lab.calls[-1] == "build":
            target = req.workspace_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("X = 1\n")
        return result

    lab.run = run


# CA-1 -----------------------------------------------------------------------------------------


def test_contract_keeps_every_agreed_term():
    agreed = sealed()
    assert agreed.confirmed and not find_gaps(agreed.terms)
    assert agreed.key == "guardar-valor" and agreed.version == 2
    assert agreed.terms.outcome == "la aplicación guarda el valor nuevo"
    assert [(c.id, c.target) for c in agreed.terms.criteria] == [("CA-1", "tests/test_app.py")]
    assert agreed.terms.decisions[0].answer == "un entero"
    assert "app.py" in agreed.terms.allowed and "docs/leer.md" not in agreed.terms.allowed
    assert agreed.max_calls == CONFIG.budget.max_order_calls and agreed.delivery
    assert load_contract(serialize_contract(agreed)) == agreed
    assert parse_terms(dump_terms(agreed.terms)) == agreed.terms


@pytest.mark.parametrize("raw", [None, "", "{", "[]", '{"version": 2}', '{"version": 1}'])
def test_missing_older_or_unreadable_contract_grants_nothing(raw):
    assert load_contract(raw) is None
    assert contract_rules(None, ["app.py"], autonomous=True) == ("contract:assisted",)


def test_digest_notices_every_term_the_budget_and_the_delivery():
    base = draft()
    changed = [
        ("guarda el valor nuevo", "guarda otro valor"), ("valor guardado cambia", "valor casi"),
        ("esencial: sí", "esencial: no"), ("[app.py, ", "["), ("un entero", "texto"),
        ("prohibir: []", "prohibir: [x]"), ("dependencias: []", "dependencias: [3.2a]"),
    ]
    digests = {draft(ORDER.replace(*change)).digest for change in changed}
    settings = [
        {"max_calls": base.max_calls + 1}, {"publish": not base.publish}, {"base_branch": "x"},
        {"automatic_merge": not base.automatic_merge},
    ]
    digests |= {base.digest, *(replace(base, **row).digest for row in settings)}
    assert len(digests) == len(changed) + 5


def test_altered_record_is_not_confirmed():
    data = json.loads(serialize_contract(sealed()))
    data["terms"]["alcance"]["permitir"].append("otro/")
    assert not load_contract(json.dumps(data)).confirmed


def consumer(tmp_path):
    """Item of an unprotected project, with the real governance and a simulated delivery."""
    lab = Lab(tmp_path)
    git(lab.repo, "remote", "add", "origin", "https://github.com/a/b.git")
    sent = with_delivery(lab)
    lab.cfg = replace(
        lab.cfg,
        # No network in tests.
        git_sync=replace(lab.cfg.git_sync, fetch_before_worktree=False, merge_before_push=False),
        risk_policy=replace(lab.cfg.risk_policy, auto_merge_low_risk=True),
    )
    backlog = BacklogService(store=lab.store, orchestrator=lab.orch)
    item = backlog.create_item(
        repo_alias="a", repo_path=lab.repo, title="encargo", details_md=ORDER
    )
    return lab, backlog, item, sent


def launch(lab, backlog, item, cfg, *, confirm=True):
    agreement = agree(item.title, cfg, item=item, confirm=confirm)
    _, task = backlog.launch_item(item.item_id, config=cfg, agreement=agreement)
    lab.task_id = task.task_id
    return agreement


def limited(cfg, order, month=30):
    return replace(cfg, budget=replace(cfg.budget, max_order_calls=order, max_month_calls=month))


@pytest.mark.parametrize("confirm", [True, False])
def test_a_higher_limit_does_not_raise_the_calls_that_were_shown(tmp_path, confirm):
    lab, backlog, item, _ = consumer(tmp_path)
    launch(lab, backlog, item, limited(lab.cfg, 1), confirm=confirm)
    lab.cfg = limited(lab.cfg, 6)
    assert "agotado" in lab.go().error and lab.calls == ["spec"]
    # An explicit extension does.
    lab.store.grant_calls(lab.task_id, 2, "ampliar-1")
    lab.orch.retry_task(lab.task_id, config=lab.cfg)
    lab.go()
    assert lab.calls == ["spec", "build", "code_audit"]


def test_removing_legacy_month_fields_does_not_open_a_frozen_task(tmp_path):
    lab, backlog, item, _ = consumer(tmp_path)
    frozen = replace(
        lab.cfg,
        budget=replace(
            lab.cfg.budget,
            max_order_calls=1,
            max_month_calls=0,
            experiment_calls=0,
            experiment=False,
        ),
    )
    launch(lab, backlog, item, frozen)
    assert lab.go().status == TaskStatus.FAILED and lab.calls == ["spec"]


@pytest.mark.parametrize(("shown", "now"), [(6, 1), (0, 1)])
def test_a_lower_limit_does_restrict_what_was_shown(tmp_path, shown, now):
    lab, backlog, item, _ = consumer(tmp_path)
    launch(lab, backlog, item, limited(lab.cfg, shown, month=shown and 30))
    lab.cfg = limited(lab.cfg, now)
    lab.go()
    assert lab.calls == ["spec"]


def test_an_order_that_nobody_saw_follows_the_current_settings(tmp_path):
    lab, backlog, item, sent = consumer(tmp_path)
    local = replace(lab.cfg, delivery=replace(lab.cfg.delivery, enabled=False))
    _, task = backlog.launch_item(item.item_id, config=limited(local, 1))
    lab.task_id, lab.cfg = task.task_id, limited(lab.cfg, 6)
    assert lab.go().status == TaskStatus.COMPLETED
    assert len(lab.calls) == 3 and [call["auto_merge"] for call in sent] == [False]


@pytest.mark.parametrize("confirm", [True, False])
def test_an_order_shown_as_local_is_never_published(tmp_path, confirm):
    lab, backlog, item, sent = consumer(tmp_path)
    launch(
        lab, backlog, item, replace(lab.cfg, delivery=replace(lab.cfg.delivery, enabled=False)),
        confirm=confirm,
    )
    assert frozen(lab, lab.task_id).delivery == "Rama local, sin PR"
    if lab.go().status == TaskStatus.AWAITING_APPROVAL:
        lab.orch.approve_task(
            lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator"
        )
    assert lab.store.get_task(lab.task_id).status == TaskStatus.COMPLETED and sent == []


def test_the_pull_request_goes_to_the_branch_that_was_shown(tmp_path):
    lab, backlog, item, sent = consumer(tmp_path)
    launch(lab, backlog, item, lab.cfg)
    lab.cfg = replace(lab.cfg, delivery=replace(lab.cfg.delivery, base_branch="produccion"))
    lab.go()
    assert [call["delivery_config"].base_branch for call in sent] == [None]


def test_delivery_can_be_turned_off_after_confirming(tmp_path):
    lab, backlog, item, sent = consumer(tmp_path)
    launch(lab, backlog, item, lab.cfg)
    lab.cfg = replace(lab.cfg, delivery=replace(lab.cfg.delivery, enabled=False))
    assert lab.go().status == TaskStatus.COMPLETED and sent == []


@pytest.mark.parametrize("shown", [True, False])
@pytest.mark.parametrize("now", [True, False])
def test_automatic_merge_needs_the_policy_when_confirming_and_when_delivering(
    tmp_path, shown, now
):
    lab, backlog, item, sent = consumer(tmp_path)
    policy = lab.cfg.risk_policy
    launch(
        lab, backlog, item,
        replace(lab.cfg, risk_policy=replace(policy, auto_merge_low_risk=shown)),
    )
    lab.cfg = replace(lab.cfg, risk_policy=replace(policy, auto_merge_low_risk=now))
    lab.go()
    assert any(call["auto_merge"] for call in sent) is (shown and now)


def test_a_merge_policy_that_changed_after_showing_it_launches_nothing(tmp_path):
    lab, backlog, item, _ = consumer(tmp_path)
    policy = replace(lab.cfg.risk_policy, auto_merge_low_risk=False)
    shown = agree(item.title, replace(lab.cfg, risk_policy=policy), item=item)
    with pytest.raises(ContractConflictError):
        backlog.launch_item(item.item_id, config=lab.cfg, agreement=shown)
    assert lab.store.list_tasks() == []


def test_no_stage_changes_the_frozen_contract(tmp_path):
    lab = Lab(tmp_path, checks=[1])
    enqueued = []
    start = lab.go
    lab.go = lambda: (enqueued.append(lab.store.get_task(lab.task_id).contract_json), start())[1]
    assert lab.start(brief=ORDER, confirm=True).status == TaskStatus.COMPLETED
    assert lab.store.get_task(lab.task_id).contract_json == enqueued[0]


def test_older_database_gains_the_column_and_its_tasks_stay_assisted(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=ORDER, confirm=True)
    with lab.store._connect() as conn:
        conn.execute("ALTER TABLE tasks DROP COLUMN contract_json")
    store = SqliteTaskStore(lab.cfg.db_path)
    store.initialize()
    assert store.get_task(lab.task_id).contract_json is None


# CA-2 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "**Resultado esperado:** x\n**Por decidir:** ninguna\n**Superficies permitidas:** `src/`",
        ORDER.replace("resultado:", "Resultado:"),
        ORDER.replace("version: 2", "version: 2\nconfirmado: true"),
        ORDER.replace("version: 2", "version: 3"),
        ORDER.replace("permitir: [", "permitir: src/ #["),
        ORDER.replace("resultado: la", "resultado: [la").replace("nuevo\n", "nuevo]\n", 1),
        ORDER.replace("esencial: sí", "esencial: quizá"),
        ORDER.replace("version: 2", "version: 2\n\t- x: ["),
        ORDER + TERMS,
        ORDER.removesuffix("```\n"),
        ORDER.replace("```contrato", "```yaml"),
        ORDER.replace("dependencias: []", "alcance: {permitir: [src/]}"),
        ORDER.replace("version: 2", "version: [2]"),
        ORDER.replace("esencial: sí", "esencial: [sí]"),
        ORDER.replace("dependencias: []", "dependencias: &a [x]\nresultado: *a"),
        ORDER.replace("resultado: la", "resultado: " + "x" * 3000),
    ],
)
def test_text_outside_the_closed_fields_is_never_a_term(text):
    terms = draft(text).terms
    assert not terms.allowed and not terms.outcome and find_gaps(terms)


def test_a_short_block_cannot_expand_into_a_huge_one():
    levels = ["a0: &a0 [x, x]"] + [
        f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 10)}]" for n in range(1, 9)
    ]
    bomb = ORDER.replace("version: 2", "\n".join([*levels, "version: *a8"]))
    terms, note = read_block(bomb)
    assert terms is None and len(note) < 200


def test_a_discarded_block_says_why_and_plain_text_says_nothing():
    assert "confirmado" in read_block(ORDER.replace("version: 2", "confirmado: true"))[1]
    assert read_block("Cambia el valor") == (None, "")


def test_words_that_yaml_would_convert_stay_as_written():
    terms, _ = read_block(ORDER.replace("respuesta: un entero", "respuesta: no"))
    assert terms.decisions[0].answer == "no"


@pytest.mark.parametrize("bad", [[], {"x": 1}, {"alcance": []}, {"resultado": 3}])
def test_a_channel_cannot_send_other_shapes(bad):
    if bad == {"alcance": []}:
        assert parse_terms(bad).allowed == ()
        return
    with pytest.raises(ContractFormatError):
        parse_terms(bad)


# CA-3 -----------------------------------------------------------------------------------------


def discovery_brief(block: str = TERMS) -> str:
    return f"---DISCOVERY_BRIEF---\nTitle: encargo\n{block}\n---END_DISCOVERY_BRIEF---"


def test_discovery_prepares_the_draft_in_the_same_answer(tmp_path):
    repo, cfg, _, runner, discovery, backlog = _setup_services(tmp_path, [discovery_brief()])
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo")
    item, session, visible = backlog.start_discovery_from_item(item.item_id, config=cfg)
    assert "```contrato" not in visible
    shown, _ = backlog.preview_contract(item, cfg)
    assert shown.terms == draft().terms and not shown.confirmed
    assert discovery.preview_contract(session, cfg)[0].digest == shown.digest


def test_prompt_asks_for_the_same_block_that_the_factory_reads(tmp_path):
    prompt = build_discovery_prompt(
        repo_path=tmp_path, initial_idea="x", turns=(), user_message="x"
    )
    assert CONTRACT_TEMPLATE in prompt and "Superficies permitidas" not in prompt
    filled = CONTRACT_TEMPLATE.replace("<product choice>", "x")
    assert read_block(filled)[0] is not None


def test_block_written_outside_the_brief_is_kept():
    raw = f"---DISCOVERY_BRIEF---\nTitle: x\n---END_DISCOVERY_BRIEF---\nListo.\n{TERMS}"
    parsed = parse_discovery_response_full(raw)
    brief = getattr(parsed, "latest_brief", None) or parsed[1]
    assert read_block(brief)[0] == draft().terms


def test_discovery_cannot_drop_what_restricts_the_item(tmp_path):
    proposed = TERMS.replace("permitir: [", "permitir: [deploy/, ")
    repo, cfg, _, _, _, backlog = _setup_services(tmp_path, [discovery_brief(proposed)])
    own = UNDECIDED.replace("prohibir: []", "prohibir: [secretos/]").replace(
        "el valor guardado cambia", "el valor cambia siempre"
    )
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo", details_md=own)
    item, _, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    shown, _ = backlog.preview_contract(item, cfg)
    assert shown.terms.forbidden == ("secretos/",)
    assert QUESTION in shown.terms.open_questions
    notes = " ".join(shown.notes)
    assert "deploy/" in notes and "CA-1" in notes


def test_an_answer_written_by_discovery_is_pointed_out(tmp_path):
    answered = UNDECIDED.replace(f'"{QUESTION}"', f'"{QUESTION}"\n    respuesta: sí')
    block = answered[answered.index("```contrato"):]
    repo, cfg, _, _, _, backlog = _setup_services(tmp_path, [discovery_brief(block)])
    item = backlog.create_item(
        repo_alias="demo", repo_path=repo, title="encargo", details_md=UNDECIDED
    )
    item, _, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    shown, _ = backlog.preview_contract(item, cfg)
    assert QUESTION not in shown.terms.open_questions
    assert any(QUESTION in note and "sí" in note for note in shown.notes)


def test_question_in_the_prose_is_pointed_out_but_does_not_block():
    shown = draft("¿Va en rojo?\n" + ORDER)
    assert any("rojo" in note for note in shown.notes) and not find_gaps(shown.terms)


def test_agents_receive_the_prose_without_the_draft_block(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=ORDER, confirm=True)
    brief = lab.store.get_task(lab.task_id).context_brief
    assert "Hay que guardar el valor" in brief and "```contrato" not in brief


# CA-4 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "gap"),
    [
        (("resultado: la aplicación guarda el valor nuevo", "resultado:"), "resultado"),
        (("esencial: sí", "esencial: no"), "criterio esencial"),
        (("prueba: new-seam-test", "prueba: a ojo"), "se comprueba CA-1"),
        (("id: CA-1", 'id: ""'), "identificador"),
        (("respuesta: un entero", "respuesta:"), "Falta decidir"),
        (("[app.py, src/, tests/, feature.py, feature.txt, test_feature.py]", "[]"), "partes"),
        (("[app.py", "[../fuera"), "../fuera"),
        (("[app.py", "[/etc/hosts"), "/etc/hosts"),
        (("[app.py", "[~/x"), "~/x"),
        (("[app.py", '["**"'), "**"),
        (("[app.py", '["."'), "«.»"),
        (("prohibir: []", "prohibir: [app.py]"), "a la vez"),
    ],
)
def test_incomplete_terms_cannot_be_confirmed(change, gap):
    text = ORDER.replace(*change)
    assert text != ORDER
    assert any(gap in line for line in find_gaps(draft(text).terms))
    with pytest.raises(ContractIncompleteError, match="."):
        sealed(text)


@pytest.mark.parametrize(
    ("change", "unusable"),
    [
        (("permitir: [", "permitir: [../x, "), True),
        (("ir: []", "ir: [app.py]"), True),
        (("respuesta: un entero", 'respuesta: ""'), False),
        (("prueba: new-seam-test", "prueba: prueba-nueva"), True),
        (("prueba: new-seam-test", "prueba: invariant:inventado"), True),
        (("prueba: new-seam-test", 'prueba: ""'), False),
    ],
)
def test_only_unusable_terms_are_errors(change, unusable):
    text = ORDER.replace(*change)
    assert text != ORDER
    errors = find_errors(draft(text).terms)
    assert bool(errors) is unusable and set(errors) <= set(find_gaps(draft(text).terms))


def test_a_plain_idea_leaves_the_terms_to_the_planner_and_never_merges_alone(tmp_path, monkeypatch):
    lab = Lab(tmp_path)
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "quiero leer mejor el hilo", lab.cfg, context_brief="quiero leer mejor el hilo"
    ).task_id
    lab.go()
    plan, build = lab.prompts["spec"][0], lab.prompts["build"][0]
    assert "launched without settling: the expected outcome; the essential criteria" in plan
    assert "Never ask about paths" in plan and "Never ask about paths" not in build
    assert not any(call["auto_merge"] for call in calls)


def test_markdown_launch_keeps_explicit_target_precedence_over_inline():
    markdown = (
        "- [CA-1] A | vehículo: existing-test (a.py::test_a) "
        "| objetivo: a.py::test_b | esencial: sí"
    )
    terms = draft(markdown).terms
    assert [(criterion.id, criterion.target) for criterion in terms.criteria] == [
        ("CA-1", "a.py::test_b")
    ]
    contract = parse_criteria_markdown(markdown, source_stage="spec")
    assert contract.validation_issues == ()
    assert [criterion.target for criterion in contract.criteria] == ["a.py::test_b"]


def test_a_criterion_with_nothing_written_cannot_be_launched():
    terms = draft(ORDER).terms
    first = terms.criteria[0]
    for blank in (replace(first, id="CA-9", text=""), replace(first, text="")):
        changed = replace(terms, criteria=(first, blank))
        assert find_errors(changed) and set(find_errors(changed)) <= set(find_gaps(changed))


@pytest.mark.parametrize("proof", ['""', "prueba-nueva"])
def test_an_essential_criterion_without_a_proof_keeps_its_text(proof):
    agreed = EffectiveContract(
        draft(ORDER.replace("prueba: new-seam-test", f"prueba: {proof}"))
    )
    text = agreed.terms.criteria[0].text
    plan = parse_criteria_markdown(
        "- Criterio (CA-1): otra cosa\n  Vehículo: new-seam-test\n  Esencial: no\n"
    )
    kept, restored = protect_criteria(agreed, plan)
    assert restored == ("CA-1",) and kept.criteria[0].criterion == text
    assert kept.criteria[0].essential
    assert kept.criteria[0].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    dropped, restored = protect_criteria(agreed, replace(plan, criteria=()))
    # Nobody chose a proof, so a person has to look.
    assert restored == ("CA-1",) and dropped.auto_merge_veto_reason
    assert "how each criterion is verified" in format_missing_terms(agreed)


def test_an_empty_criterion_does_not_erase_the_text_of_the_plan():
    order = draft(ORDER)
    blank = replace(order.terms.criteria[0], text="")
    agreed = EffectiveContract(replace(order, terms=replace(order.terms, criteria=(blank,))))
    plan = planned("new-seam-test")
    assert protect_criteria(agreed, plan) == (plan, ())


def test_the_planner_keeps_what_the_person_did_write():
    text = """Leer mejor.

```contrato
version: 2
criterios:
  - id: CA-1
    texto: se lee entero
    prueba: new-seam-test
```
"""
    contract = EffectiveContract(draft(text))
    missing = format_missing_terms(contract)
    assert "the files or folders" in missing and "essential criteria" not in missing
    assert "CA-1: se lee entero" in format_contract(contract)
    assert "other files are not authorized" not in format_contract(contract)
    assert format_missing_terms(EffectiveContract(sealed())) == ""


@pytest.mark.parametrize("by", ["", "web:agent", "web:builder", "telegram:1", "cli:ana", "agent"])
def test_only_a_person_in_kband_confirms(by):
    with pytest.raises(ContractConflictError):
        seal(
            draft(), agree("encargo", CONFIG, brief=ORDER, by=by),
            source_revision(ORDER, None, None), at="x",
        )


def test_an_issue_is_never_confirmed(tmp_path):
    lab = Lab(tmp_path)
    with pytest.raises(ContractConflictError):
        lab.orch.enqueue_task(
            lab.repo, "encargo", lab.cfg, context_brief=ORDER, source_issue_number=7,
            agreement=agree("encargo", lab.cfg, brief=ORDER),
        )
    assert lab.store.list_tasks() == []


def test_what_changed_since_it_was_shown_launches_nothing(tmp_path):
    repo, cfg, store, _, _, backlog = _setup_services(tmp_path, [])
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo", details_md=ORDER)
    seen = agree("encargo", cfg, item=item)
    backlog.update_item(item.item_id, details_md=ORDER + "\nOtra cosa.")
    with pytest.raises(ContractConflictError):
        backlog.launch_item(item.item_id, config=cfg, agreement=seen)
    item = backlog.get_item(item.item_id)
    budget = replace(cfg, budget=replace(cfg.budget, max_order_calls=99))
    with pytest.raises(ContractConflictError):
        backlog.launch_item(item.item_id, config=budget, agreement=agree("encargo", cfg, item=item))
    assert store.list_tasks() == [] and backlog.get_item(item.item_id).task_id is None


def test_edited_terms_are_what_is_frozen(tmp_path):
    repo, cfg, store, _, _, backlog = _setup_services(tmp_path, [])
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo", details_md=ORDER)
    shown, rev = backlog.preview_contract(item, cfg)
    edited = replace(shown, terms=replace(shown.terms, allowed=("app.py",)))
    agreement = replace(
        agree("encargo", cfg, item=item), terms=dump_terms(edited.terms), digest=edited.digest
    )
    assert agreement.source_rev == rev
    _, task = backlog.launch_item(item.item_id, config=cfg, agreement=agreement)
    agreed = frozen(store, task.task_id)
    assert agreed.confirmed and agreed.terms.allowed == ("app.py",)


# CA-5 -----------------------------------------------------------------------------------------


def test_repeating_the_same_confirmation_returns_the_same_task(tmp_path):
    repo, cfg, store, _, _, backlog = _setup_services(tmp_path, [])
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo", details_md=ORDER)
    agreement = agree("encargo", cfg, item=item)
    found, errors, gate = [], [], threading.Barrier(4)

    def launch():
        gate.wait()
        try:
            found.append(backlog.launch_item(item.item_id, config=cfg, agreement=agreement)[1])
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=launch) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and len({task.task_id for task in found}) == 1
    backlog._store = SqliteTaskStore(cfg.db_path)
    again = backlog.launch_item(item.item_id, config=cfg, agreement=agreement)[1]
    assert again.task_id == found[0].task_id and len(store.list_tasks()) == 1
    with pytest.raises(ValueError):
        backlog.launch_item(
            item.item_id, config=cfg, agreement=replace(agreement, digest="0" * 64)
        )


@pytest.mark.parametrize("confirm", [True, False])
def test_an_old_confirmation_does_not_relaunch_a_cancelled_order(tmp_path, confirm):
    lab, backlog, item, _ = consumer(tmp_path)
    old = launch(lab, backlog, item, lab.cfg, confirm=confirm)
    for _ in range(2):
        lab.orch.cancel_task(lab.task_id)
        backlog.sync_task_status(lab.task_id)
        with pytest.raises(ContractConflictError):
            backlog.launch_item(item.item_id, config=lab.cfg, agreement=old)
        # Confirming again what is shown now does launch it, and only once.
        first = lab.task_id
        old = launch(lab, backlog, backlog.get_item(item.item_id), lab.cfg, confirm=confirm)
        assert lab.task_id != first
    if confirm:
        assert backlog.launch_item(item.item_id, config=lab.cfg, agreement=old)[1].task_id == (
            lab.task_id
        )
    states = [task.status for task in lab.store.list_tasks()]
    assert states.count(TaskStatus.QUEUED) == 1 and len(states) == 3


def test_a_known_digest_does_not_cover_other_terms(tmp_path):
    lab, backlog, item, _ = consumer(tmp_path)
    agreement = launch(lab, backlog, item, lab.cfg)
    for terms in ({**agreement.terms, "resultado": "otro"}, {"resultado": 3}):
        with pytest.raises((InvalidStateTransitionError, ContractFormatError)):
            backlog.launch_item(
                item.item_id, config=lab.cfg, agreement=replace(agreement, terms=terms)
            )
    assert len(lab.store.list_tasks()) == 1


@pytest.mark.parametrize("confirm", [True, False])
def test_a_launched_conversation_compares_the_terms_and_not_only_the_digest(tmp_path, confirm):
    repo, cfg, _, _, discovery, _ = _setup_services(tmp_path, [discovery_brief()])
    session, _ = discovery.start_session(
        chat_id=1, repo_alias="demo", repo_path=repo, initial_idea="idea", config=cfg
    )
    agreement = agree(
        discovery.preview_contract(session, cfg)[0].title, cfg, session=session, confirm=confirm
    )
    launch = {"session_id": session.session_id, "config": cfg}
    _, task = discovery.confirm_session(**launch, agreement=agreement)
    other = replace(agreement, terms={**agreement.terms, "resultado": "otro"})
    with pytest.raises(ContractConflictError):
        discovery.confirm_session(**launch, agreement=other)
    again = discovery.confirm_session(**launch, agreement=agreement)[1]
    assert again.task_id == task.task_id


def test_a_confirmed_conversation_does_not_accept_another_contract(tmp_path):
    repo, cfg, store, _, discovery, backlog = _setup_services(tmp_path, [discovery_brief()])
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo")
    item, session, _ = backlog.start_discovery_from_item(item.item_id, config=cfg)
    seen = agree("encargo", cfg, item=item, session=session)
    launch = {"session_id": session.session_id, "config": cfg}
    _, task = discovery.confirm_session(**launch, agreement=seen)
    assert frozen(store, task.task_id).confirmed
    assert discovery.confirm_session(**launch, agreement=seen)[1].task_id == task.task_id
    with pytest.raises(ContractConflictError):
        discovery.confirm_session(**launch, agreement=replace(seen, digest="0" * 64))


# CA-6 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("brief", "confirm"), [(None, False), ("Cambia el valor", False), (ORDER, False), (ORDER, True)]
)
def test_only_a_confirmed_contract_can_merge_automatically(tmp_path, monkeypatch, brief, confirm):
    lab = Lab(tmp_path)
    start = lab.start
    seen = permissive(lab, monkeypatch)
    # Assisted work also runs to the end and prepares its delivery.
    assert start(brief=brief, confirm=confirm).status == TaskStatus.COMPLETED
    assert seen == [confirm]
    assert ("contract:assisted" in rules_of(lab)) is not confirm


def test_confirming_does_not_turn_on_the_merge_policy(tmp_path, monkeypatch):
    lab = Lab(tmp_path)
    start = lab.start
    seen = permissive(lab, monkeypatch)
    lab.cfg = replace(lab.cfg, risk_policy=replace(lab.cfg.risk_policy, auto_merge_low_risk=False))
    start(brief=ORDER, confirm=True)
    assert not any(seen)


@pytest.mark.parametrize("confirm", [False, True])
def test_retrying_only_the_delivery_keeps_the_same_rule(tmp_path, monkeypatch, confirm):
    lab = Lab(tmp_path)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = failing_delivery(lab)
    lab.cfg = replace(lab.cfg, git_sync=replace(lab.cfg.git_sync, merge_before_push=False))
    task = start(brief=ORDER, confirm=confirm)
    if task.status == TaskStatus.AWAITING_APPROVAL:
        with pytest.raises(PrDeliveryError):
            lab.orch.approve_task(lab.task_id, config=lab.cfg, approved_by="web:operator")
        lab.orch._fail_task(
            lab.task_id, current_stage="risk_gate", error="PR delivery failed: push rejected"
        )
    lab.orch.retry_task(lab.task_id, target_stage="delivery", config=lab.cfg)
    lab.go()
    assert [call["auto_merge"] for call in calls] == [confirm]


def with_delivery(lab):
    calls = []

    def deliver_pr(**kwargs):
        calls.append(kwargs)
        return PrDeliveryResult(kwargs["branch_name"], "https://github.com/a/b/pull/1")

    lab.orch._pr_delivery = SimpleNamespace(deliver_pr=deliver_pr)
    lab.cfg = replace(lab.cfg, delivery=DeliveryConfig(enabled=True))
    return calls


def test_the_factory_itself_needs_approval_even_with_a_confirmed_contract(tmp_path):
    lab = Lab(tmp_path)
    origin = "https://github.com/org/compass-factory.git"
    subprocess.run(["git", "remote", "add", "origin", origin], cwd=lab.repo, check=True)
    calls = with_delivery(lab)
    lab.cfg = replace(
        lab.cfg,
        risk_policy=replace(lab.cfg.risk_policy, auto_merge_low_risk=True),
        governance=GovernanceConfig(protected_repos=("github.com/org/compass-factory",)),
        # No network in tests.
        git_sync=replace(
            lab.cfg.git_sync, fetch_before_worktree=False, merge_before_push=False
        ),
    )
    done = lab.start(brief=ORDER, confirm=True)
    assert done.status == TaskStatus.AWAITING_APPROVAL, done.error
    assert lab.orch._contract(lab.store.get_task(lab.task_id)).confirmed
    assert not any(call["auto_merge"] for call in calls)
    for actor, revision in (("agent:builder", "HEAD"), ("web:operator", None)):
        with pytest.raises(MergeAuthorizationError):
            lab.orch.approve_task(
                lab.task_id, merge=True, config=lab.cfg, approved_by=actor,
                expected_revision=revision,
            )
    assert not any(call["auto_merge"] for call in calls)


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def head(lab) -> str:
    """What the candidate of the task is now, read from Git."""
    cwd = lab.store.get_task(lab.task_id).worktree_path
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def reviewed_revision(lab) -> str:
    """What the person has on screen and sends back."""
    task = lab.store.get_task(lab.task_id)
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    return evidence.merge_governance.candidate_head_sha


def identified(lab, monkeypatch, remote):
    """The remote is a local folder, so its name has to be simulated."""
    manager = lab.orch._worktree_manager
    identity = manager.inspect_repo_identity
    monkeypatch.setattr(
        manager,
        "inspect_repo_identity",
        lambda *a, **k: replace(identity(*a, **k), normalized_remote=remote, identity_issues=()),
    )


def with_remote(lab, tmp_path, theirs):
    """Real remote whose main branch advances while the task is being built."""
    git(tmp_path, "init", "--bare", "remote.git")
    git(lab.repo, "branch", "-M", "main")
    git(lab.repo, "remote", "add", "origin", str(tmp_path / "remote.git"))
    git(lab.repo, "push", "-u", "origin", "main")
    lab.cfg = replace(lab.cfg, delivery=replace(lab.cfg.delivery, base_branch="main"))
    agent, other = lab.run, tmp_path / "other"

    def run(req):
        if "Stage: " not in req.prompt:  # Solves the conflict and touches something else.
            (req.workspace_dir / "app.py").write_text("VALUE = 5\n")
            (req.workspace_dir / "extra.py").write_text("X = 1\n")
            git(req.workspace_dir, "add", ".")
            # Moving the reference must not hide what was added.
            git(req.workspace_dir, "update-ref", "refs/remotes/origin/main", "HEAD")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
        result = agent(req)
        if lab.calls[-1] == "build":
            git(tmp_path, "clone", "-b", "main", "remote.git", "other")
            (other / theirs).write_text("VALUE = 7\n")
            git(other, "add", ".")
            git(other, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-m", "x")
            git(other, "push", "origin", "main")
        return result

    lab.run = run


def test_what_others_merged_meanwhile_does_not_belong_to_the_task(tmp_path, monkeypatch):
    lab = Lab(tmp_path)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    with_remote(lab, tmp_path, "elsewhere.py")
    assert start(brief=ORDER, confirm=True).status == TaskStatus.COMPLETED
    assert calls[-1]["auto_merge"] is True


@pytest.mark.parametrize("stages", [STAGES, UNAUDITED])
@pytest.mark.parametrize("confirm", [True, False])
@pytest.mark.parametrize("rule", ["outside-scope", "forbidden"])
def test_leaving_the_limits_when_solving_a_conflict_waits_and_says_it(
    tmp_path, monkeypatch, confirm, rule, stages
):
    lab = Lab(tmp_path, stages=stages)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    with_remote(lab, tmp_path, "app.py")
    brief = ORDER if rule == "outside-scope" else ORDER.replace("ir: []", "ir: [extra.py]")
    assert start(brief=brief, confirm=confirm).status == TaskStatus.AWAITING_APPROVAL
    assert not any(call["auto_merge"] for call in calls)
    assert f"contract:{rule}:extra.py" in rules_of(lab)
    asked = [e for e in lab.events if e.event_type == "task_awaiting_approval"]
    assert "extra.py" in asked[-1].message
    if stages is UNAUDITED:
        assert asked[-1] is lab.events[-1]
    else:  # The conflict changed what was audited, so that is audited first.
        assert lab.calls.count("code_audit") == 2
    done = lab.orch.approve_task(lab.task_id, config=lab.cfg, approved_by="web:operator")
    assert done.status == TaskStatus.COMPLETED


@pytest.mark.parametrize("merge", [True, None])
def test_an_approval_does_not_cover_what_a_later_conflict_adds(tmp_path, monkeypatch, merge):
    lab = Lab(tmp_path, stages=UNAUDITED)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = with_delivery(lab)
    lab.cfg = replace(
        lab.cfg,
        delivery=replace(lab.cfg.delivery, draft_on_high_risk=False, merge_on_human_approval=True),
    )
    also_writes(lab, "other.py")
    with_remote(lab, tmp_path, "app.py")
    brief = ORDER.replace("ir: []", "ir: [extra.py]")
    assert start(brief=brief, confirm=True).status == TaskStatus.AWAITING_APPROVAL
    assert calls == []

    def approve(revision=None):
        return lab.orch.approve_task(
            lab.task_id, merge=merge, config=lab.cfg, approved_by="web:operator",
            expected_revision=revision,
        )

    seen = head(lab)
    with pytest.raises(MergeAuthorizationError, match="extra.py") as refused:
        approve()
    assert refused.value.status_code == 409
    assert [call["auto_merge"] for call in calls] == [False]  # Published to be reviewed.
    assert "extra.py" in calls[0]["body"] and "extra.py" in lab.events[-1].message
    assert lab.store.get_task(lab.task_id).status == TaskStatus.AWAITING_APPROVAL
    assert "contract:forbidden:extra.py" in rules_of(lab)
    # The same request again, or the one of the earlier candidate, is not a new decision.
    for revision in (None, seen, head(lab)[:12]):
        with pytest.raises(MergeAuthorizationError, match="extra.py") as refused:
            approve(revision)
        assert refused.value.status_code == 409 and head(lab) in str(refused.value)
    assert len(calls) == 1 and lab.store.get_task(lab.task_id).status == (
        TaskStatus.AWAITING_APPROVAL
    )
    done = approve(head(lab))
    assert done.status == TaskStatus.COMPLETED and calls[-1]["auto_merge"] is True


@pytest.mark.parametrize("error", [None, 409])
def test_a_failed_delivery_while_approving_does_not_accept_the_old_request(
    tmp_path, monkeypatch, error
):
    """Unprotected project with the real governance. The delivery fails after synchronizing."""
    lab = Lab(tmp_path, stages=UNAUDITED)
    remote = "github.com/a/b"
    identified(lab, monkeypatch, remote)
    calls = with_delivery(lab)
    deliver = lab.orch._pr_delivery.deliver_pr
    failures = [PrDeliveryError("connection reset", status_code=error)] if error else [
        PrDeliveryError("connection reset")
    ]

    def flaky(**kwargs):
        if failures:
            raise failures.pop()
        return deliver(**kwargs)

    lab.orch._pr_delivery = SimpleNamespace(deliver_pr=flaky)
    lab.cfg = replace(
        lab.cfg, delivery=replace(lab.cfg.delivery, draft_on_high_risk=False),
    )
    also_writes(lab, "other.py")
    with_remote(lab, tmp_path, "app.py")
    brief = ORDER.replace("ir: []", "ir: [extra.py]")
    assert lab.start(brief=brief, confirm=True).status == TaskStatus.AWAITING_APPROVAL
    old = reviewed_revision(lab)
    assert old == head(lab)

    def approve(revision):
        return lab.orch.approve_task(
            lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator",
            expected_revision=revision,
        )

    with pytest.raises((PrDeliveryError, MergeAuthorizationError), match="extra.py"):
        approve(old)
    for revision in (old, None):
        with pytest.raises(MergeAuthorizationError, match="extra.py"):
            approve(revision)
    assert calls == [] and reviewed_revision(lab) == head(lab) != old
    assert approve(reviewed_revision(lab)).status == TaskStatus.COMPLETED
    assert [call["auto_merge"] for call in calls] == [True]


@pytest.mark.parametrize("fails", ["delivery", "checks", None])
def test_an_approval_covers_the_content_of_a_file_and_not_only_its_name(
    tmp_path, monkeypatch, fails
):
    lab = Lab(tmp_path, stages=UNAUDITED)
    identified(lab, monkeypatch, "github.com/a/b")
    calls = failing_delivery(lab, failures=int(fails == "delivery"))
    lab.cfg = replace(lab.cfg, delivery=replace(lab.cfg.delivery, draft_on_high_risk=False))
    also_writes(lab, "extra.py")
    with_remote(lab, tmp_path, "app.py")
    agent = lab.run

    def rewrites(req):
        result = agent(req)
        if "Stage: " not in req.prompt:
            (req.workspace_dir / "extra.py").write_text("X = 'nobody saw this'\n")
            git(req.workspace_dir, "add", ".")
        return result

    lab.run = rewrites
    brief = ORDER.replace("ir: []", "ir: [extra.py]")
    assert lab.start(brief=brief, confirm=True).status == TaskStatus.AWAITING_APPROVAL
    old = reviewed_revision(lab)
    if fails == "checks":  # Stops after merging and before looking at the limits.
        evidence = lab.orch._delivery_evidence

        def broken(*args, **kwargs):
            monkeypatch.setattr(lab.orch, "_delivery_evidence", evidence)
            raise PrDeliveryError("interrupted")

        monkeypatch.setattr(lab.orch, "_delivery_evidence", broken)

    def approve(revision):
        return lab.orch.approve_task(
            lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator",
            expected_revision=revision,
        )

    for _ in range(3):
        with pytest.raises((PrDeliveryError, MergeAuthorizationError)):
            approve(old)
    assert not any(call["auto_merge"] for call in calls)
    # What the person sees now is the current revision, so nobody is left without a way out.
    assert reviewed_revision(lab) == head(lab) != old
    assert lab.events[-1].candidate_head_sha == head(lab)
    assert "extra.py" in lab.events[-1].message
    assert approve(reviewed_revision(lab)).status == TaskStatus.COMPLETED
    assert calls[-1]["auto_merge"] is True


def test_a_pause_after_building_does_not_ask_for_the_limits_of_the_earlier_build(tmp_path):
    lab, _, _, _ = consumer(tmp_path)
    also_writes(lab, "extra.py")
    lab.cfg = replace(
        lab.cfg,
        stages=tuple(replace(s, require_approval=s.id == "build") for s in lab.cfg.stages),
    )
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "encargo", lab.cfg, context_brief=ORDER
    ).task_id
    assert lab.go().current_stage == "build"
    lab.orch.approve_task(lab.task_id, config=lab.cfg)
    assert lab.go().current_stage == "risk_gate"
    seen = reviewed_revision(lab)
    lab.orch.feedback_task(lab.task_id, "cambia algo", config=lab.cfg)
    assert lab.go().current_stage == "build"
    for revision in (seen, None):  # kband and Telegram.
        if lab.store.get_task(lab.task_id).status == TaskStatus.AWAITING_APPROVAL:
            lab.orch.approve_task(lab.task_id, config=lab.cfg, expected_revision=revision)
    assert lab.go().current_stage == "risk_gate"
    assert "contract:outside-scope:extra.py" in rules_of(lab)
    with pytest.raises(MergeAuthorizationError, match="extra.py"):
        lab.orch.approve_task(lab.task_id, config=lab.cfg, expected_revision=seen)


def test_the_committed_content_of_a_path_includes_links_and_absences(tmp_path):
    lab = Lab(tmp_path)
    read = lab.orch._worktree_manager.committed_content
    (lab.repo / "ñ [1].py").symlink_to("app.py")
    odd = [":(x)", ":x.py", "*"]  # Git would read them as patterns.
    for name in odd:
        (lab.repo / name).write_text("X = 1\n")
    git(lab.repo, "add", ".")
    git(lab.repo, "commit", "-m", "link")
    many = read(lab.repo, [*odd, *(f"node_modules/{n}/index.js" for n in range(60_000))])
    assert len({many[name] for name in odd}) == 1 and many[":(x)"].startswith("100644")
    before = read(lab.repo, ["app.py", "ñ [1].py", "missing"])
    assert before["missing"] == "" and before["app.py"] and before["ñ [1].py"].startswith("120000")
    (lab.repo / "app.py").write_text("VALUE = 8\n")
    assert read(lab.repo, ["app.py"])["app.py"] == before["app.py"]  # Not committed yet.
    git(lab.repo, "commit", "-am", "x")
    assert read(lab.repo, ["app.py"])["app.py"] != before["app.py"]


@pytest.mark.parametrize("delivery", [True, False])
def test_approving_the_plan_does_not_approve_what_the_build_adds(tmp_path, delivery):
    lab, _, _, sent = consumer(tmp_path)
    lab.cfg = replace(
        lab.cfg,
        delivery=replace(lab.cfg.delivery, enabled=delivery),
        stages=tuple(s for s in lab.cfg.stages if s.id != "risk_gate"),
    )
    also_writes(lab, "extra.py")
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "encargo", lab.cfg, context_brief=ORDER, pause_after_spec=True,
        agreement=agree("encargo", lab.cfg, brief=ORDER),
    ).task_id

    def approve(revision=None):
        return lab.orch.approve_task(
            lab.task_id, config=lab.cfg, approved_by="web:operator", expected_revision=revision
        )

    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    approve()
    assert lab.go().status == TaskStatus.AWAITING_APPROVAL
    with pytest.raises(MergeAuthorizationError, match="extra.py"):
        approve()
    assert reviewed_revision(lab) == head(lab)
    assert approve(reviewed_revision(lab)).status == TaskStatus.COMPLETED
    assert not any(call["auto_merge"] for call in sent)


def test_limits_of_an_earlier_build_do_not_block_approving_a_new_plan(tmp_path):
    lab, _, _, _ = consumer(tmp_path)
    also_writes(lab, "extra.py")
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "encargo", lab.cfg, context_brief=ORDER, pause_after_spec=True
    ).task_id
    lab.go()
    lab.orch.approve_task(lab.task_id, config=lab.cfg)
    assert lab.go().current_stage == "risk_gate"
    lab.orch.feedback_task(lab.task_id, "otro plan", target_stage="spec", config=lab.cfg)
    assert lab.go().current_stage == "spec"
    assert lab.orch.approve_task(lab.task_id, config=lab.cfg).status == TaskStatus.QUEUED
    assert lab.go().current_stage == "risk_gate"
    with pytest.raises(MergeAuthorizationError, match="extra.py"):
        lab.orch.approve_task(lab.task_id, config=lab.cfg)


def test_a_stage_after_the_gate_cannot_leave_the_limits_without_delivery(tmp_path):
    lab = Lab(tmp_path)
    lab.cfg = replace(lab.cfg, stages=tuple(s for s in lab.cfg.stages if s.id != "risk_gate"))
    also_writes(lab, "extra.py")
    assert lab.start(brief=ORDER, confirm=True).status == TaskStatus.AWAITING_APPROVAL
    assert "contract:outside-scope:extra.py" in rules_of(lab)


def failing_delivery(lab, failures=1):
    calls, deliver = with_delivery(lab), lab.orch._pr_delivery.deliver_pr
    pending = [None] * failures

    def flaky(**kwargs):
        if pending:
            pending.pop()
            raise PrDeliveryError("connection reset")
        return deliver(**kwargs)

    lab.orch._pr_delivery = SimpleNamespace(deliver_pr=flaky)
    return calls


@pytest.mark.parametrize("confirm", [True, False])
@pytest.mark.parametrize("gate", [True, False])
def test_a_failed_delivery_does_not_make_a_broken_limit_known(
    tmp_path, monkeypatch, confirm, gate
):
    lab = Lab(tmp_path, stages=UNAUDITED)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = failing_delivery(lab, failures=2)
    if gate:
        with_remote(lab, tmp_path, "app.py")
    else:
        lab.cfg = replace(
            lab.cfg,
            stages=tuple(s for s in lab.cfg.stages if s.id != "risk_gate"),
            git_sync=replace(lab.cfg.git_sync, merge_before_push=False),
        )
        also_writes(lab, "extra.py")
    task = start(brief=ORDER.replace("ir: []", "ir: [extra.py]"), confirm=confirm)
    for _ in range(2):
        assert task.status == TaskStatus.FAILED
        lab.orch.retry_task(lab.task_id, config=lab.cfg)
        task = lab.go()
    assert task.status == TaskStatus.AWAITING_APPROVAL
    assert "extra.py" in lab.events[-1].message and "extra.py" in calls[-1]["body"]
    assert not any(call["auto_merge"] for call in calls)
    # The approval does cover it, also when that delivery fails and is repeated.
    done = lab.orch.approve_task(lab.task_id, config=lab.cfg, approved_by="web:operator")
    assert done.status == TaskStatus.COMPLETED


def test_the_retry_does_not_count_what_others_merged(tmp_path, monkeypatch):
    lab = Lab(tmp_path)
    start = lab.start
    permissive(lab, monkeypatch)
    calls = failing_delivery(lab)
    with_remote(lab, tmp_path, "elsewhere.py")
    assert start(brief=ORDER, confirm=True).status == TaskStatus.FAILED
    lab.orch.retry_task(lab.task_id, config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED and calls[-1]["auto_merge"] is True


def test_a_protected_merge_can_approve_the_new_exact_revision(tmp_path, monkeypatch):
    lab = Lab(tmp_path, stages=UNAUDITED)
    start = lab.start
    evaluate = lab.orch._evaluate_task_merge_governance
    permissive(lab, monkeypatch)
    monkeypatch.setattr(lab.orch, "_evaluate_task_merge_governance", evaluate)
    calls = []

    def deliver(**kwargs):
        calls.append(kwargs)
        url = "https://github.com/org/compass-factory/pull/1"
        return PrDeliveryResult(kwargs["branch_name"], url)

    lab.orch._pr_delivery = SimpleNamespace(deliver_pr=deliver)
    remote = "github.com/org/compass-factory"
    identified(lab, monkeypatch, remote)
    lab.cfg = replace(
        lab.cfg,
        delivery=replace(lab.cfg.delivery, enabled=True),
        governance=GovernanceConfig(protected_repos=(remote,)),
    )
    with_remote(lab, tmp_path, "elsewhere.py")
    brief = ORDER.replace("ir: []", "ir: [extra.py]")
    assert start(brief=brief, confirm=True).status == TaskStatus.AWAITING_APPROVAL
    other = tmp_path / "other"  # The main branch moves again, now with a conflict.
    (other / "app.py").write_text("VALUE = 9\n")
    git(other, "add", ".")
    git(other, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-m", "y")
    git(other, "push", "origin", "main")

    def reviewed():
        return reviewed_revision(lab)

    def approve(revision):
        return lab.orch.approve_task(
            lab.task_id, merge=True, config=lab.cfg, approved_by="web:operator",
            expected_revision=revision,
        )

    def approved_limits():
        steps = lab.store.list_step_runs(lab.task_id)
        return [step.summary for step in steps if step.stage_id == "contract_limits"]

    first = reviewed()
    with pytest.raises(MergeAuthorizationError):  # A rejected approval approves no limit.
        approve("0" * 40)
    assert approved_limits() == []
    with pytest.raises(MergeAuthorizationError, match="extra.py"):
        approve(first)
    assert calls[-1]["auto_merge"] is False and reviewed() != first
    with pytest.raises(MergeAuthorizationError):  # What was approved before is not this.
        approve(first)
    assert calls[-1]["auto_merge"] is False
    done = approve(reviewed())
    assert done.status == TaskStatus.COMPLETED and calls[-1]["auto_merge"] is True
    assert "extra.py" in approved_limits()[-1]
    # Writing down the limits is not another intervention of the person.
    report = summarize_delivery([(done, lab.store.list_step_runs(lab.task_id), [], [])])
    kinds = [event["kind"] for event in report["tasks"][0]["events"]]
    assert kinds.count("approval") == 1
    assert kinds.count("assisted") == 1  # Only the approval that had to be repeated.


# CA-7 -----------------------------------------------------------------------------------------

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
        lab.repo, "encargo", lab.cfg, context_brief=ORDER, workflow_name=workflow,
        agreement=agree("encargo", lab.cfg, brief=ORDER),
    ).task_id
    lab.go()
    task = lab.store.get_task(lab.task_id)
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    kept = next(c for c in evidence.criteria.criteria if c.id == "CA-1")
    assert kept.criterion == "el valor guardado cambia"
    assert kept.essential and kept.vehicle_kind.value == "new-seam-test"
    restored = [s for s in lab.store.list_step_runs(lab.task_id) if s.status == "restored"]
    assert restored and all("CA-1" in step.summary for step in restored)


def test_criterion_known_only_to_the_contract_reaches_the_plan():
    agreed = EffectiveContract(sealed())
    kept, restored = protect_criteria(agreed, parse_criteria_markdown(WEAKER["dropped"]))
    assert {c.id for c in kept.criteria} == {"CA-1", "CA-9"} and restored == ("CA-1",)


def planned(vehicle: str):
    return parse_criteria_markdown(
        "- Criterio (CA-1): el valor guardado cambia\n"
        f"  Vehículo: {vehicle}\n  Esencial: sí\n",
        available_invariants=("saldo", "otro"),
    )


@pytest.mark.parametrize("vehicle", ["visual-check", "manual-only", "invariant:otro"])
def test_automatic_proof_cannot_become_a_look_or_another_invariant(vehicle):
    agreed = EffectiveContract(
        draft(ORDER.replace("prueba: new-seam-test", "prueba: invariant:saldo"))
    )
    kept, restored = protect_criteria(agreed, planned(vehicle))
    assert restored == ("CA-1",) and kept.criteria[0].invariant_id == "saldo"


def test_plan_may_choose_a_better_test_without_being_corrected():
    kept, restored = protect_criteria(
        EffectiveContract(sealed()), planned("existing-test (tests/test_otro.py)")
    )
    assert restored == () and kept.criteria[0].target == "tests/test_otro.py"


# CA-8 -----------------------------------------------------------------------------------------


def rules(changed, text=ORDER):
    return contract_rules(EffectiveContract(draft(text)), changed, autonomous=False)


def test_scope_compares_whole_paths_and_the_forbidden_prevails():
    assert rules(["app.py", "src/a.py"]) == ()
    assert rules(["src2/a.py"]) == ("contract:outside-scope:src2/a.py",)
    text = ORDER.replace("prohibir: []", "prohibir: [src/secreto, docs/brain/, specs/9]")
    changed = ["src/a.py", "src/secreto/b.py", "docs/brain/handoff.md", "specs/9/spec.md"]
    assert rules(changed, text) == (
        "contract:forbidden:docs/brain/handoff.md",
        "contract:forbidden:specs/9/spec.md",
        "contract:forbidden:src/secreto/b.py",
    )


@pytest.mark.parametrize(
    "spelling", ["./src/a.py", "././src/a.py", "src/./a.py", "src//a.py", "src/a.py/."]
)
def test_every_spelling_of_a_forbidden_path_forbids_it(spelling):
    text = ORDER.replace("prohibir: []", f"prohibir: [{spelling}]")
    assert rules(["src/a.py"], text) == ("contract:forbidden:src/a.py",)


def test_process_documents_never_cover_code_nor_protected_surfaces():
    assert rules(["specs/1/spec.md", "odd/tasks/x.md", "docs/brain/handoff.md"]) == ()
    outside = [
        "docs/brain/architecture.md", "docs/brain/decisions/0001-x.md", "odd/run.sh", "specs/x.py",
    ]
    assert rules(outside) == tuple(f"contract:outside-scope:{path}" for path in outside)


@pytest.mark.parametrize("autonomous", [True, False])
@pytest.mark.parametrize("confirm", [True, False])
@pytest.mark.parametrize("rule", ["outside-scope", "forbidden"])
def test_change_out_of_bounds_waits_for_a_person(tmp_path, autonomous, confirm, rule):
    lab = Lab(tmp_path)
    lab.cfg = replace(
        lab.cfg, risk_policy=replace(lab.cfg.risk_policy, auto_merge_low_risk=autonomous)
    )
    also_writes(lab, "extra.py")
    brief = ORDER if rule == "outside-scope" else ORDER.replace("ir: []", "ir: [extra.py]")
    assert lab.start(brief=brief, confirm=confirm).status == TaskStatus.AWAITING_APPROVAL
    code = f"contract:{rule}:extra.py"
    assert code in rules_of(lab) and "extra.py" in explain_risk_rule(code).explanation


@pytest.mark.parametrize("target", ["/etc", "missing", "app.py"])
def test_a_new_link_counts_as_a_changed_file(tmp_path, target):
    lab = Lab(tmp_path)
    (lab.repo / "link").symlink_to(target)
    changed, added, _ = inspect_worktree_diff(lab.repo)
    assert "link" in changed and added == 1
    assert "link" in {d.path for d in inspect_worktree_diff_details(lab.repo)}


# CA-9 -----------------------------------------------------------------------------------------


def test_well_defined_order_reaches_the_builder_without_questions(tmp_path):
    lab = Lab(tmp_path)
    assert lab.start(brief=ORDER, confirm=True).status == TaskStatus.COMPLETED
    assert lab.calls[:2] == ["spec", "build"]
    assert "Frozen order contract" in lab.prompts["build"][0]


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
    lab.start(brief=f'```contrato\ndecisiones: [{{pregunta: "{QUESTION}"}}]\n```')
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
    assert lab.orch._contract(lab.store.get_task(lab.task_id)).awaiting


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


# CA-11 ----------------------------------------------------------------------------------------


def step(n, runner, status, summary):
    counts = (0.0, 0, 0, 0, 0.0)
    return StepRunRecord(
        n, "t", "spec", None, runner, None, 1, 0, status, *counts, summary, None, ""
    )


def test_an_answer_extends_the_contract_without_changing_the_original():
    raw = serialize_contract(draft(UNDECIDED))
    before = effective_contract(raw)
    asked = step(1, "order_contract", "open_decisions", QUESTION)
    after = effective_contract(raw, [asked, step(2, "human_governance", "approved", "sin él")])
    assert before.awaiting and not after.awaiting
    assert after.original == before.original and after.revision != before.revision
    stale = contract_rules(after, ["app.py"], autonomous=False, evidence_revision=before.revision)
    assert stale == ("contract:stale-evidence",)
    assert not contract_rules(
        after, ["app.py"], autonomous=False, evidence_revision=after.revision
    )


def test_checks_record_the_contract_they_were_made_for(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=UNDECIDED)
    lab.orch.approve_task(lab.task_id, note="sin historial", config=lab.cfg)
    assert lab.go().status == TaskStatus.COMPLETED
    task = lab.store.get_task(lab.task_id)
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    assert evidence.contract_revision == lab.orch._contract(task).revision
    assert evidence.contract_revision != load_contract(task.contract_json).digest


# CA-12 ----------------------------------------------------------------------------------------


def test_changed_item_is_shown_and_never_replaces_the_frozen_order(tmp_path):
    repo, cfg, store, _, _, backlog = _setup_services(tmp_path, [])
    item = backlog.create_item(repo_alias="demo", repo_path=repo, title="encargo", details_md=ORDER)
    agreement = agree("encargo", cfg, item=item)
    _, task = backlog.launch_item(item.item_id, config=cfg, agreement=agreement)
    orch = backlog._orchestrator
    assert orch.order_change(store.get_task(task.task_id)) is None
    backlog.update_item(item.item_id, details_md=ORDER.replace("un entero", "texto"))
    task = store.get_task(task.task_id)
    change = orch.order_change(task)
    assert "-    respuesta: un entero" in change and "+    respuesta: texto" in change
    assert load_contract(task.contract_json).terms.decisions[0].answer == "un entero"


def test_contract_notes_are_not_counted_as_paid_calls(tmp_path):
    lab = Lab(tmp_path)
    lab.start(brief=ORDER)
    paid = summarize_usage(lab.store.list_step_runs(lab.task_id))["calls"]
    for status in ("restored", "open_decisions"):
        lab.store.record_step_run(
            lab.task_id, StepRunInput(stage_id="spec", runner="order_contract", status=status)
        )
    assert summarize_usage(lab.store.list_step_runs(lab.task_id))["calls"] == paid


def test_an_empty_answer_is_not_told_as_a_missing_contract() -> None:
    for raw in ("", " \n"):
        visible, brief, split = parse_discovery_response_full(raw)
        assert visible.startswith("El agente terminó sin responder, así que no hay contrato.")
        assert brief is None and split is None
