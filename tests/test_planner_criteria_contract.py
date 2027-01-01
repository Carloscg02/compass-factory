"""Spec 90: planner criteria survive from the planner output to Verify."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from test_criteria_integration import _init_git_repo, _make_config, _ScriptedRunner

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.contract import (
    EffectiveContract,
    TaskContract,
    effective_contract,
    load_contract,
    parse_planned_criteria,
    parse_terms,
    protect_criteria,
    read_block,
)
from compass_factory.core.criteria import (
    extract_criteria_from_worktree,
    format_criteria_prompt_context,
    format_discovery_invariants_context,
    merge_criteria_contracts,
    parse_criteria_markdown,
)
from compass_factory.core.criterion_evidence import project_criterion_evidence
from compass_factory.core.criterion_tests import cited_tests, read_report, read_web_reports
from compass_factory.core.models import (
    ArtifactsConfig,
    CriteriaContract,
    CriterionTest,
    RiskLevel,
    RiskPolicyConfig,
    RunResult,
    RunStatus,
    TaskStatus,
    VerificationVehicleKind,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.risk_gate import evaluate_risk
from compass_factory.core.verification import (
    build_verification_evidence,
    deserialize_verification_evidence,
    serialize_verification_evidence,
    verification_evidence_to_dict,
)

REAL_PYTEST = f'"{sys.executable}" -B -m pytest -q -p no:cacheprovider'

OBSERVED_PLANNER_OUTPUT = """Explicación breve.

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Una importación de adaptadores desde el dominio recibe TID251."
      esencial: sí
      prueba: new-seam-test
      objetivo: "tests/test_architecture_lint.py::test_core_import_of_adapter_triggers_tid251"
    - texto: "El dominio no importa adaptadores desde ningún módulo."
      esencial: sí
      prueba: existing-test
      objetivo: "tests/test_architecture_lint.py::test_domain_imports_clean"
    - texto: "La regla TID251 se aplica también a helpers compartidos."
      esencial: sí
      prueba: new-seam-test
      objetivo: "tests/test_architecture_lint.py::test_shared_helper_import"
    - texto: "El informe nombra el archivo infractor."
      esencial: sí
      prueba: existing-test
      objetivo: "tests/test_architecture_lint.py::test_report_names_file"
    - texto: "Observar si un modelo real corrige la infracción."
      esencial: no
      prueba: manual-only
      objetivo: ""
```

### Registro de Cobertura Pendiente

La reacción del modelo se observa en otro encargo.
"""

CANONICAL_PLANNER_OUTPUT = """```contrato
version: 2
resultado: el dominio queda limpio
criterios:
  - id: CA-9
    texto: "Criterio explícito"
    prueba: existing-test
    objetivo: "tests/test_a.py::test_a"
  - texto: "Criterio sin id uno"
    prueba: new-seam-test
    objetivo: "tests/test_b.py::test_b"
  - texto: "Criterio sin id dos"
    prueba: manual-only
    esencial: no
    objetivo: ""
decisiones:
  - pregunta: "¿Permiso?"
    respuesta: "sí"
alcance:
  permitir: [src/]
```
"""


def test_planner_output_accepts_observed_variant_and_preserves_fields() -> None:
    contract = parse_planned_criteria(OBSERVED_PLANNER_OUTPUT, source_stage="explore")
    assert contract.validation_issues == ()
    assert [c.id for c in contract.criteria] == ["CA-1", "CA-2", "CA-3", "CA-4", "CA-5"]
    assert [c.criterion for c in contract.criteria] == [
        "Una importación de adaptadores desde el dominio recibe TID251.",
        "El dominio no importa adaptadores desde ningún módulo.",
        "La regla TID251 se aplica también a helpers compartidos.",
        "El informe nombra el archivo infractor.",
        "Observar si un modelo real corrige la infracción.",
    ]
    assert [c.vehicle_raw for c in contract.criteria] == [
        "new-seam-test",
        "existing-test",
        "new-seam-test",
        "existing-test",
        "manual-only",
    ]
    assert [c.essential for c in contract.criteria] == [True, True, True, True, False]
    assert [c.target for c in contract.criteria] == [
        "tests/test_architecture_lint.py::test_core_import_of_adapter_triggers_tid251",
        "tests/test_architecture_lint.py::test_domain_imports_clean",
        "tests/test_architecture_lint.py::test_shared_helper_import",
        "tests/test_architecture_lint.py::test_report_names_file",
        "",
    ]
    assert contract.criteria[0].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert contract.criteria[4].vehicle_kind is VerificationVehicleKind.MANUAL_ONLY
    assert "La reacción del modelo se observa en otro encargo." in contract.pending_coverage


def test_planner_output_accepts_canonical_block_and_keeps_explicit_and_stable_ids() -> None:
    contract = parse_planned_criteria(
        CANONICAL_PLANNER_OUTPUT,
        source_stage="explore",
        reserved_ids=("CA-1", "CA-2"),
    )
    assert contract.validation_issues == ()
    assert [c.id for c in contract.criteria] == ["CA-9", "CA-3", "CA-4"]
    assert [c.criterion for c in contract.criteria] == [
        "Criterio explícito",
        "Criterio sin id uno",
        "Criterio sin id dos",
    ]
    assert contract.criteria[0].vehicle_kind is VerificationVehicleKind.EXISTING_TEST
    assert contract.criteria[1].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert contract.criteria[1].target == "tests/test_b.py::test_b"
    assert contract.criteria[2].vehicle_kind is VerificationVehicleKind.MANUAL_ONLY
    assert contract.criteria[2].essential is False


def test_compatibility_variant_does_not_grant_launch_terms() -> None:
    text = """### Criteria Verification Contract
```yaml
contrato:
  resultado: "otro resultado"
  decisiones:
    - pregunta: "¿Ampliamos alcance?"
      respuesta: "sí"
  alcance:
    permitir: [src/]
  criterios:
    - id: CA-1
      texto: "Criterio observado"
      prueba: existing-test
      objetivo: "tests/test_a.py::test_a"
```
"""
    terms, note = read_block(text)
    assert terms is None and note == ""
    planned = parse_planned_criteria(text, source_stage="explore")
    assert [c.id for c in planned.criteria] == ["CA-1"]


MARKDOWN_PREVIOUS = (
    "- [CA-1] Criterio markdown vigente | vehículo: existing-test "
    "(`tests/test_a.py::test_a`) | esencial: sí\n\n"
)


@pytest.mark.parametrize(
    "declaration",
    [
        "### Criteria Verification Contract\n```yaml\ncontrato: [no cierra\n```\n",
        "### Criteria Verification Contract\n```yaml\nraiz: {}\n```\n",
        "### Criteria Verification Contract\n```yaml\ncontrato:\n  criterios: []\n",
        "### Criteria Verification Contract\n```yaml\ncontrato:\n  criterios:\n"
        "    - texto: \"Sin prueba\"\n```\n",
        "### Criteria Verification Contract\n```yaml\ncontrato:\n  criterios:\n"
        '    - texto: "Escape fuera de rango."\n'
        "      prueba: new-seam-test\n"
        '      objetivo: "\\U00110000"\n'
        "```\n",
        "```contrato\nversion: 2\ncriterios:\n"
        '  - texto: "Escape fuera de rango."\n'
        "    prueba: new-seam-test\n"
        '    objetivo: "\\U00110000"\n'
        "```\n",
    ],
)
def test_malformed_declared_block_records_issue_without_erasing_markdown(
    declaration: str,
) -> None:
    contract = parse_planned_criteria(
        MARKDOWN_PREVIOUS + declaration,
        source_stage="explore",
    )
    assert [c.id for c in contract.criteria] == ["CA-1"]
    assert contract.criteria[0].criterion == "Criterio markdown vigente"
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


def test_ambiguous_multiple_declarations_record_issue_and_ignore_blocks() -> None:
    text = (
        CANONICAL_PLANNER_OUTPUT
        + "\n"
        + """### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Otro criterio"
      prueba: existing-test
      objetivo: "tests/test_c.py::test_c"
```
"""
    )
    contract = parse_planned_criteria(text, source_stage="explore")
    assert contract.criteria == ()
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


def test_invalid_vehicle_in_declared_block_records_issue_and_keeps_valid_rows() -> None:
    text = """### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Criterio con vehículo inventado"
      prueba: llm-judge
    - id: CA-2
      texto: "Criterio válido"
      prueba: existing-test
      objetivo: "tests/test_a.py::test_a"
```
"""
    contract = parse_planned_criteria(text, source_stage="explore")
    assert [c.id for c in contract.criteria] == ["CA-2"]
    assert contract.criteria[0].criterion == "Criterio válido"
    assert any("llm-judge" in issue for issue in contract.validation_issues)
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


def test_examples_outside_declarations_are_ignored() -> None:
    text = """~~~~markdown
### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Ejemplo dentro de documentación"
      prueba: llm-judge
```
~~~~

```yaml
contrato:
  criterios:
    - texto: "YAML suelto sin título"
      prueba: manual-only
```

### Example
```yaml
contrato:
  criterios:
    - texto: "Ejemplo bajo otro título"
      prueba: manual-only
```
"""
    contract = parse_planned_criteria(text, source_stage="explore")
    assert contract.has_content is False
    assert contract.validation_issues == ()


def test_malformed_declaration_does_not_erase_previous_or_allow_auto_merge() -> None:
    previous = parse_criteria_markdown(MARKDOWN_PREVIOUS, source_stage="explore")
    broken = parse_planned_criteria(
        "### Criteria Verification Contract\n```yaml\ncontrato: [no cierra\n```\n",
        source_stage="explore",
    )
    merged = merge_criteria_contracts(previous, broken)
    assert [c.id for c in merged.criteria] == ["CA-1"]
    assert merged.validation_issues
    evaluation = evaluate_risk(
        changed_files=["app.py"],
        added_lines=1,
        deleted_lines=0,
        policy=RiskPolicyConfig(auto_merge_low_risk=True),
        criteria=merged,
    )
    assert evaluation.auto_merge_allowed is False
    assert evaluation.requires_human_approval is True
    assert "criteria:validation-issues" in evaluation.triggered_rules


def _run_odd(
    tmp_path: Path,
    monkeypatch,
    *,
    explorer_output: str,
    implement_output: str,
    context_brief: str | None = None,
    real_pytest: bool = False,
):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    config = _make_config(
        tmp_path / "cfg",
        repo,
        workflow="odd",
        auto_merge_low_risk=False,
    )
    if real_pytest:
        config = replace(
            config,
            commands=replace(config.commands, test_cmd=REAL_PYTEST),
            timeouts=replace(config.timeouts, command_timeout_sec=60),
        )
    store = SqliteTaskStore(config.db_path)
    store.initialize()

    def handler(req, _idx: int) -> RunResult:
        if "Stage: explore\n" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=explorer_output,
            )
        if "Stage: implement\n" in req.prompt:
            (req.workspace_dir / "app.py").write_text(
                "def ok() -> bool:\n    return True\n# odd\n", encoding="utf-8"
            )
            (req.workspace_dir / "test_app.py").write_text(implement_output, encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented.")
        if "Stage: review\n" in req.prompt:
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="OK")

    runner = _ScriptedRunner("stub", handler)
    registry = RunnerRegistry()
    registry.register("stub", runner)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        artifact_store=LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts")),
    )
    kwargs = {"context_brief": context_brief} if context_brief is not None else {}
    task = orchestrator.enqueue_task(repo, "Flujo ODD", config, workflow_name="odd", **kwargs)
    final = orchestrator.run_task(task.task_id, repo, config)
    fresh = store.get_task(task.task_id)
    evidence = deserialize_verification_evidence(
        (fresh or final).verification_evidence_json
    )
    return final, runner, evidence


BASE_TEST_APP = (
    "from app import ok\n\n"
    "def test_ok() -> None:\n"
    "    assert ok()\n\n"
    "def test_nuevo() -> None:\n"
    "    assert ok()\n\n"
    "def test_no_existe_otro() -> None:\n"
    "    assert ok()\n"
)


REAL_ODD_EXPLORE = """SPEC_DECISION: PROCEED
## Allowed edit surfaces
- app.py
- test_app.py

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "El test nuevo demuestra el cambio."
      esencial: sí
      prueba: new-seam-test
      objetivo: "test_app.py::test_nuevo"
    - texto: "El objetivo ausente no se sustituye por otro nombre."
      esencial: sí
      prueba: new-seam-test
      objetivo: "test_app.py::test_no_existe"
    - texto: "Observar el resultado manualmente."
      esencial: no
      prueba: manual-only
      objetivo: ""
```

### Registro de Cobertura Pendiente

La reacción manual se observa fuera de la suite.
"""


def test_odd_without_initial_criteria_reaches_builder_and_verify_attributes_exact_target(
    tmp_path: Path,
    monkeypatch,
) -> None:
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=REAL_ODD_EXPLORE,
        implement_output=BASE_TEST_APP,
        real_pytest=True,
    )
    assert final.status is TaskStatus.COMPLETED
    assert len(runner.requests) == 3
    implement_prompt = next(r.prompt for r in runner.requests if "Stage: implement\n" in r.prompt)
    assert "test_app.py::test_nuevo" in implement_prompt
    assert "test_app.py::test_no_existe" in implement_prompt
    assert "CA-1" in implement_prompt and "CA-2" in implement_prompt
    assert "exact test identifier" in implement_prompt.lower()

    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.all_checks_passed is True
    assert evidence.criteria is not None
    assert evidence.criteria.criteria[2].vehicle_kind is VerificationVehicleKind.MANUAL_ONLY
    assert [c.id for c in evidence.criteria.criteria] == ["CA-1", "CA-2", "CA-3"]
    assert [c.target for c in evidence.criteria.criteria] == [
        "test_app.py::test_nuevo",
        "test_app.py::test_no_existe",
        "",
    ]
    assert "La reacción manual se observa fuera de la suite." in (
        evidence.criteria.pending_coverage
    )
    assert evidence.criterion_tests == (
        CriterionTest("test_app.py::test_nuevo", "pass"),
        CriterionTest("test_app.py::test_no_existe", "absent"),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    by_id = {item.criterion_id: item for item in projection.items}
    assert by_id["CA-1"].state == "pass"
    assert by_id["CA-1"].test == "test_app.py::test_nuevo"
    assert by_id["CA-2"].state == "absent"
    assert by_id["CA-2"].test == "test_app.py::test_no_existe"
    assert by_id["CA-3"].state != "pass"


@pytest.mark.parametrize(
    "declaration",
    [
        "### Criteria Verification Contract\n```yaml\ncontrato: [no cierra\n```\n",
        "### Criteria Verification Contract\n```yaml\ncontrato:\n  criterios:\n"
        '    - texto: "Escape fuera de rango."\n'
        "      prueba: new-seam-test\n"
        '      objetivo: "\\U00110000"\n'
        "```\n",
        "```contrato\nversion: 2\ncriterios:\n"
        '  - texto: "Escape fuera de rango."\n'
        "    prueba: new-seam-test\n"
        '    objetivo: "\\U00110000"\n'
        "```\n",
    ],
)
def test_odd_malformed_planner_block_records_issue_and_keeps_previous_criteria(
    tmp_path: Path,
    monkeypatch,
    declaration: str,
) -> None:
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=(
            "SPEC_DECISION: PROCEED\n"
            "## Allowed edit surfaces\n- app.py\n"
            f"{declaration}"
        ),
        implement_output=BASE_TEST_APP,
        context_brief=(
            "- [CA-1] Criterio acordado | vehículo: existing-test "
            "(`test_app.py::test_ok`) | esencial: sí"
        ),
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.all_checks_passed is True
    assert evidence.criteria is not None
    assert [c.id for c in evidence.criteria.criteria] == ["CA-1"]
    assert evidence.criteria.criteria[0].criterion == "Criterio acordado"
    assert evidence.criteria.criteria[0].target == "test_app.py::test_ok"
    assert evidence.criteria.validation_issues
    assert evidence.criterion_tests == (CriterionTest("test_app.py::test_ok", "pass"),)
    assert evidence.risk_level is RiskLevel.LOW_RISK
    assert "criteria:validation-issues" in evidence.triggered_risk_rules


def test_planner_and_builder_instructions_match_reader_and_exact_test_ids() -> None:
    discovery = format_discovery_invariants_context(())
    assert "```contrato" in discovery
    assert "```yaml" not in discovery
    assert "heading with a fenced" not in discovery

    planner = format_discovery_invariants_context((), include_variant=True)
    assert "```contrato" in planner
    assert "Criteria Verification Contract" in planner
    assert "```yaml" in planner
    assert "contrato:" in planner

    contract = parse_planned_criteria(OBSERVED_PLANNER_OUTPUT, source_stage="explore")
    builder = format_criteria_prompt_context(contract, stage_role="builder")
    assert "exact test identifier" in builder.lower()
    assert (
        "tests/test_architecture_lint.py::test_core_import_of_adapter_triggers_tid251"
        in builder
    )
    assert "test_architecture_lint.py" in builder

    auditor = format_criteria_prompt_context(contract, auditor=True, stage_role="auditor")
    assert "exact test identifier" not in auditor.lower()


@pytest.mark.parametrize(
    "declaration",
    [
        "### Criteria Verification Contract\n```contrato\nversion: 2\ncriterios:\n"
        "  - texto: \"Criterio canónico bajo título.\"\n"
        "    prueba: existing-test\n"
        "    objetivo: \"tests/test_a.py::test_a\"\n```\n",
        "### Criteria Verification Contract\n"
        "- [CA-1] Criterio markdown vigente | vehículo: existing-test "
        "(`tests/test_a.py::test_a`) | esencial: sí\n",
    ],
)
def test_heading_with_single_contrato_block_or_markdown_has_no_spurious_issue(
    declaration: str,
) -> None:
    contract = parse_planned_criteria(declaration, source_stage="explore")
    assert contract.validation_issues == ()
    assert [c.id for c in contract.criteria] == ["CA-1"]


@pytest.mark.parametrize(
    "declaration",
    [
        "### Criteria Verification Contract\n```yaml\ncontrato:\n  criterios:\n```\n",
        "### Criteria Verification Contract\n```yaml\ncontrato:\n  criterios: []\n```\n",
        "```contrato\nversion: 2\ncriterios:\n```\n",
        "```contrato\nversion: 2\ncriterios: []\n```\n",
    ],
)
def test_empty_criteria_declaration_records_issue_and_vetoes_auto_merge(
    declaration: str,
) -> None:
    contract = parse_planned_criteria(
        MARKDOWN_PREVIOUS + declaration,
        source_stage="explore",
    )
    assert [c.id for c in contract.criteria] == ["CA-1"]
    assert contract.criteria[0].criterion == "Criterio markdown vigente"
    assert any("lista «criterios»" in issue for issue in contract.validation_issues)
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize(
    ("target", "junit_name"),
    [
        ("tests/test_mod.py::test_case[a  b]", "test_case[a b]"),
        ("tests/test_mod.py::test_case[a b]", "test_case[a  b]"),
    ],
)
def test_junit_result_matches_exact_parametrized_identifier_spaces(
    target: str,
    junit_name: str,
) -> None:
    declaration = f"""### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Criterio parametrizado."
      prueba: new-seam-test
      objetivo: "{target}"
```
"""
    contract = parse_planned_criteria(declaration, source_stage="explore")
    assert contract.criteria[0].target == target
    assert cited_tests(contract) == (target,)
    other_xml = (
        "<testsuite>"
        f'<testcase classname="tests.test_mod" name="{junit_name}"/>'
        "</testsuite>"
    )
    assert read_report(other_xml, cited_tests(contract)) == (
        CriterionTest(target, "absent"),
    )
    function = target.partition("::")[2]
    exact_xml = (
        "<testsuite>"
        f'<testcase classname="tests.test_mod" name="{function}"/>'
        "</testsuite>"
    )
    assert read_report(exact_xml, cited_tests(contract)) == (
        CriterionTest(target, "pass"),
    )


def test_markdown_parser_ignores_tilde_and_nested_long_fence_examples() -> None:
    text = """~~~markdown
- [CA-99] Ejemplo con tilde | vehículo: llm-judge | esencial: sí
### Registro de Cobertura Pendiente
- Nota falsa con tilde.
~~~

````markdown
- [CA-98] Ejemplo en cerca larga | vehículo: llm-judge | esencial: sí
```yaml
- [CA-97] Ejemplo anidado | vehículo: llm-judge | esencial: sí
```
### Registro de Cobertura Pendiente
- Nota falsa anidada.
````

- [CA-1] Criterio real | vehículo: existing-test (`tests/test_a.py::test_a`) | esencial: sí

### Registro de Cobertura Pendiente
- Nota real.
"""
    contract = parse_criteria_markdown(text, source_stage="spec")
    assert contract.validation_issues == ()
    assert [c.id for c in contract.criteria] == ["CA-1"]
    assert contract.pending_coverage == ("Nota real.",)


def test_planner_ignores_fenced_examples_in_criteria_and_pending_notes() -> None:
    text = """~~~markdown
### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Ejemplo con tilde."
      prueba: llm-judge
```
### Registro de Cobertura Pendiente
- Nota falsa con tilde.
~~~

````markdown
### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Ejemplo anidado."
      prueba: llm-judge
```
### Registro de Cobertura Pendiente
- Nota falsa anidada.
````

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Criterio real."
      prueba: existing-test
      objetivo: "tests/test_a.py::test_a"
```

### Registro de Cobertura Pendiente

Nota real.
"""
    contract = parse_planned_criteria(text, source_stage="explore")
    assert contract.validation_issues == ()
    assert [c.criterion for c in contract.criteria] == ["Criterio real."]
    assert contract.pending_coverage == ("Nota real.",)


def test_repeated_plan_without_ids_does_not_multiply_criteria_with_evidence() -> None:
    first = parse_planned_criteria(OBSERVED_PLANNER_OUTPUT, source_stage="explore")
    repeated = parse_planned_criteria(
        OBSERVED_PLANNER_OUTPUT,
        source_stage="explore",
        reserved_ids=[criterion.id for criterion in first.criteria],
    )
    merged = merge_criteria_contracts(first, repeated)
    assert [criterion.id for criterion in merged.criteria] == [
        "CA-1",
        "CA-2",
        "CA-3",
        "CA-4",
        "CA-5",
    ]
    assert [criterion.criterion for criterion in merged.criteria] == [
        criterion.criterion for criterion in first.criteria
    ]
    assert [criterion.target for criterion in merged.criteria] == [
        criterion.target for criterion in first.criteria
    ]
    assert merged.pending_coverage == first.pending_coverage


def test_repeated_plan_respects_explicit_ids_and_keeps_different_criteria() -> None:
    base_text = """### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Criterio A."
      prueba: existing-test
      objetivo: "tests/test_a.py::test_a"
    - texto: "Criterio B."
      prueba: existing-test
      objetivo: "tests/test_b.py::test_b"
```
"""
    first = parse_planned_criteria(base_text, source_stage="explore")
    repeated_text = """### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Criterio A."
      prueba: existing-test
      objetivo: "tests/test_a.py::test_a"
    - id: CA-9
      texto: "Criterio explícito."
      prueba: existing-test
      objetivo: "tests/test_c.py::test_c"
    - texto: "Criterio D distinto."
      prueba: existing-test
      objetivo: "tests/test_d.py::test_d"
```
"""
    repeated = parse_planned_criteria(
        repeated_text,
        source_stage="explore",
        reserved_ids=[criterion.id for criterion in first.criteria],
    )
    merged = merge_criteria_contracts(first, repeated)
    by_id = {criterion.id: criterion for criterion in merged.criteria}
    assert list(by_id) == ["CA-1", "CA-2", "CA-9", "CA-4"]
    assert by_id["CA-1"].criterion == "Criterio A."
    assert by_id["CA-2"].criterion == "Criterio B."
    assert by_id["CA-9"].criterion == "Criterio explícito."
    assert by_id["CA-4"].criterion == "Criterio D distinto."


BASE_CRITERION_A = """### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - id: CA-1
      texto: "Criterio A."
      prueba: existing-test
      objetivo: "tests/test_a.py::test_a"
```
"""


def _conflicting_plan(*, with_id_first: bool) -> str:
    criterion_a = (
        '    - texto: "Criterio A."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_a.py::test_a"\n'
    )
    criterion_b = (
        "    - id: CA-1\n"
        '      texto: "Criterio B."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_b.py::test_b"\n'
    )
    body = criterion_b + criterion_a if with_id_first else criterion_a + criterion_b
    return (
        "### Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        f"{body}"
        "```\n"
    )


@pytest.mark.parametrize("with_id_first", [False, True])
def test_conflicting_explicit_id_preserves_previous_criterion_without_frozen_contract(
    with_id_first: bool,
) -> None:
    base = parse_planned_criteria(BASE_CRITERION_A, source_stage="explore")
    incoming = parse_planned_criteria(
        _conflicting_plan(with_id_first=with_id_first),
        source_stage="explore",
        reserved_ids=[criterion.id for criterion in base.criteria],
    )
    merged = merge_criteria_contracts(base, incoming)
    assert [criterion.id for criterion in merged.criteria] == ["CA-1"]
    assert merged.criteria[0].criterion == "Criterio A."
    assert merged.criteria[0].target == "tests/test_a.py::test_a"
    assert merged.validation_issues
    assert merged.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize("with_id_first", [False, True])
def test_conflicting_explicit_id_preserves_frozen_criterion_and_records_issue(
    with_id_first: bool,
) -> None:
    terms = parse_terms(
        {
            "version": 2,
            "resultado": "resultado",
            "criterios": [
                {
                    "id": "CA-1",
                    "texto": "Criterio A.",
                    "prueba": "existing-test",
                    "objetivo": "tests/test_a.py::test_a",
                    "esencial": "sí",
                }
            ],
        }
    )
    frozen = EffectiveContract(
        TaskContract(
            source="source",
            key="key",
            title="title",
            terms=terms,
            max_calls=1,
            order="order",
        )
    )
    planned = parse_planned_criteria(
        _conflicting_plan(with_id_first=with_id_first),
        source_stage="explore",
        reserved_ids=["CA-1"],
    )
    kept, _restored = protect_criteria(frozen, planned)
    assert [criterion.id for criterion in kept.criteria] == ["CA-1"]
    assert kept.criteria[0].criterion == "Criterio A."
    assert kept.criteria[0].target == "tests/test_a.py::test_a"
    assert kept.validation_issues
    assert kept.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize(
    ("canonical", "declaration"),
    [
        (
            True,
            "```contrato\nversion: 2\ncriterios:\n"
            '  - texto: "Criterio."\n'
            "    prueba: new-seam-test\n"
            '    objetivo: "tests/test_mod.py::test_case[a{b}b]"\n'
            "```\n",
        ),
        (
            False,
            "### Criteria Verification Contract\n```yaml\ncontrato:\n  criterios:\n"
            '    - texto: "Criterio."\n'
            "      prueba: new-seam-test\n"
            '      objetivo: "tests/test_mod.py::test_case[a{b}b]"\n'
            "```\n",
        ),
    ],
)
@pytest.mark.parametrize("separator", ["\t", "\u00a0"])
def test_incompatible_objective_whitespace_is_rejected_in_both_plan_formats(
    canonical: bool,
    declaration: str,
    separator: str,
) -> None:
    contract = parse_planned_criteria(
        declaration.format(b=separator),
        source_stage="explore",
    )
    assert contract.criteria == ()
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"
    assert cited_tests(contract) == ()


def _planned_declaration(
    *,
    canonical: bool,
    rows: str,
) -> str:
    if canonical:
        return f"```contrato\nversion: 2\ncriterios:\n{rows}```\n"
    return (
        "### Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        f"{rows}"
        "```\n"
    )


def _criterion_row(
    *,
    canonical: bool,
    fields: list[tuple[str, str]],
) -> str:
    base = "  " if canonical else "    "
    return "".join(
        f"{base}{'- ' if index == 0 else '  '}{key}: {value}\n"
        for index, (key, value) in enumerate(fields)
    )


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
def test_double_space_test_identifier_is_preserved_in_either_field_and_format(
    canonical: bool,
    field: str,
) -> None:
    target = "tests/test_mod.py::test_case[a  b]"
    if field == "prueba":
        fields = [
            ("texto", '"Criterio parametrizado."'),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
    else:
        fields = [
            ("texto", '"Criterio parametrizado."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    row = _criterion_row(canonical=canonical, fields=fields)
    declaration = _planned_declaration(canonical=canonical, rows=row)
    contract = parse_planned_criteria(declaration, source_stage="explore")
    assert contract.validation_issues == ()
    assert [criterion.target for criterion in contract.criteria] == [target]
    assert cited_tests(contract) == (target,)


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
@pytest.mark.parametrize("separator", ["\t", "\u00a0"])
def test_incompatible_whitespace_in_prueba_or_objetivo_is_rejected_in_both_formats(
    canonical: bool,
    field: str,
    separator: str,
) -> None:
    target = f"tests/test_mod.py::test_case[a{separator}b]"
    if field == "prueba":
        fields = [
            ("texto", '"Criterio con tabulador o NBSP."'),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
    else:
        fields = [
            ("texto", '"Criterio con tabulador o NBSP."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    row = _criterion_row(canonical=canonical, fields=fields)
    contract = parse_planned_criteria(
        _planned_declaration(canonical=canonical, rows=row),
        source_stage="explore",
    )
    assert contract.criteria == ()
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"
    assert cited_tests(contract) == ()


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize(
    ("inline_target", "explicit_target"),
    [
        ("test_app.py::test_ausente", "test_app.py::test_nuevo"),
        ("tests/test_mod.py::test_case[a  b]", "tests/test_mod.py::test_case[a b]"),
        ("a.test.ts::Works", "a.test.ts::Works."),
    ],
)
def test_conflicting_inline_and_explicit_targets_rejected_keeping_previous_and_independent_rows(
    canonical: bool,
    inline_target: str,
    explicit_target: str,
) -> None:
    markdown = (
        "- [CA-1] Criterio previo. | vehículo: existing-test "
        "(`test_app.py::test_ok`) | esencial: sí\n\n"
    )
    rows = _criterion_row(
        canonical=canonical,
        fields=[
            ("id", "CA-2"),
            ("texto", '"Criterio contradictorio."'),
            ("prueba", f'"new-seam-test ({inline_target})"'),
            ("objetivo", f'"{explicit_target}"'),
        ],
    ) + _criterion_row(
        canonical=canonical,
        fields=[
            ("id", "CA-3"),
            ("texto", '"Criterio independiente."'),
            ("prueba", "existing-test"),
            ("objetivo", '"test_app.py::test_ok"'),
        ],
    )
    contract = parse_planned_criteria(
        markdown + _planned_declaration(canonical=canonical, rows=rows),
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == ["CA-1", "CA-3"]
    assert [criterion.target for criterion in contract.criteria] == [
        "test_app.py::test_ok",
        "test_app.py::test_ok",
    ]
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"
    assert inline_target not in cited_tests(contract)
    assert explicit_target not in cited_tests(contract)


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize(
    "target",
    [
        "test_app.py::test_nuevo",
        "tests/test_mod.py::test_case[a  b]",
        "a.test.ts::Works.",
    ],
)
def test_identical_inline_and_explicit_targets_are_accepted_in_both_formats(
    canonical: bool,
    target: str,
) -> None:
    rows = _criterion_row(
        canonical=canonical,
        fields=[
            ("texto", '"Criterio con objetivo repetido."'),
            ("prueba", f'"new-seam-test ({target})"'),
            ("objetivo", f'"{target}"'),
        ],
    )
    contract = parse_planned_criteria(
        _planned_declaration(canonical=canonical, rows=rows),
        source_stage="explore",
    )
    assert contract.validation_issues == ()
    assert [criterion.target for criterion in contract.criteria] == [target]
    assert cited_tests(contract) == (target,)


@pytest.mark.parametrize("canonical", [False, True])
def test_markdown_yaml_conflict_keeps_markdown_criterion_and_vetoes_auto_merge(
    canonical: bool,
) -> None:
    markdown = (
        "- [CA-1] Criterio Markdown A. | vehículo: existing-test "
        "(`test_app.py::test_ausente`) | esencial: sí\n\n"
    )
    yaml_row = _criterion_row(
        canonical=canonical,
        fields=[
            ("id", "CA-1"),
            ("texto", '"Criterio YAML B."'),
            ("prueba", "new-seam-test"),
            ("objetivo", '"test_app.py::test_nuevo"'),
        ],
    )
    contract = parse_planned_criteria(
        markdown + _planned_declaration(canonical=canonical, rows=yaml_row),
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == ["CA-1"]
    criterion = contract.criteria[0]
    assert criterion.criterion == "Criterio Markdown A."
    assert criterion.target == "test_app.py::test_ausente"
    assert criterion.vehicle_kind is VerificationVehicleKind.EXISTING_TEST
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize("canonical", [False, True])
def test_markdown_yaml_identical_duplicate_has_no_conflict(canonical: bool) -> None:
    markdown = (
        "- [CA-1] Criterio A. | vehículo: existing-test "
        "(`tests/test_a.py::test_a`) | esencial: sí\n\n"
    )
    yaml_row = _criterion_row(
        canonical=canonical,
        fields=[
            ("id", "CA-1"),
            ("texto", '"Criterio A."'),
            ("prueba", "existing-test"),
            ("objetivo", '"tests/test_a.py::test_a"'),
            ("esencial", "sí"),
        ],
    )
    contract = parse_planned_criteria(
        markdown + _planned_declaration(canonical=canonical, rows=yaml_row),
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == ["CA-1"]
    assert contract.criteria[0].criterion == "Criterio A."
    assert contract.criteria[0].target == "tests/test_a.py::test_a"
    assert contract.validation_issues == ()
    assert contract.auto_merge_veto_reason is None


def test_markdown_yaml_conflict_keeps_independent_rows() -> None:
    markdown = (
        "- [CA-1] Criterio A. | vehículo: existing-test "
        "(`tests/test_a.py::test_a`) | esencial: sí\n"
        "- [CA-2] Criterio Markdown M. | vehículo: existing-test "
        "(`tests/test_m.py::test_m`) | esencial: sí\n\n"
    )
    rows = (
        "    - id: CA-1\n"
        '      texto: "Criterio B."\n'
        "      prueba: new-seam-test\n"
        '      objetivo: "tests/test_b.py::test_b"\n'
        "    - id: CA-9\n"
        '      texto: "Criterio YAML D."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_d.py::test_d"\n'
    )
    declaration = (
        "### Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        f"{rows}"
        "```\n"
    )
    contract = parse_planned_criteria(
        markdown + declaration,
        source_stage="explore",
    )
    by_id = {criterion.id: criterion for criterion in contract.criteria}
    assert list(by_id) == ["CA-1", "CA-2", "CA-9"]
    assert by_id["CA-1"].criterion == "Criterio A."
    assert by_id["CA-2"].criterion == "Criterio Markdown M."
    assert by_id["CA-9"].criterion == "Criterio YAML D."
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


def test_explicit_id_refinement_between_stages_is_not_conflict() -> None:
    base = parse_planned_criteria(BASE_CRITERION_A, source_stage="explore")
    refined = parse_planned_criteria(
        _planned_declaration(
            canonical=False,
            rows=_criterion_row(
                canonical=False,
                fields=[
                    ("id", "CA-1"),
                    ("texto", '"Criterio A refinado."'),
                    ("prueba", "new-seam-test"),
                    ("objetivo", '"tests/test_a.py::test_a_refinado"'),
                ],
            ),
        ),
        source_stage="plan",
    )
    merged = merge_criteria_contracts(base, refined)
    assert [criterion.id for criterion in merged.criteria] == ["CA-1"]
    assert merged.criteria[0].criterion == "Criterio A refinado."
    assert merged.criteria[0].target == "tests/test_a.py::test_a_refinado"
    assert merged.validation_issues == ()


@pytest.mark.parametrize("canonical", [False, True])
def test_markdown_and_unnamed_yaml_literal_target_keeps_id_and_literal_origin(
    canonical: bool,
) -> None:
    target = "tests/test_a.py::test_case[a`b]"
    markdown = (
        f"- [CA-1] Criterio A. | vehículo: existing-test ({target}) | esencial: sí\n\n"
    )
    row = _criterion_row(
        canonical=canonical,
        fields=[
            ("texto", '"Criterio A."'),
            ("prueba", "existing-test"),
            ("objetivo", f'"{target}"'),
        ],
    )
    contract = parse_planned_criteria(
        markdown + _planned_declaration(canonical=canonical, rows=row),
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == ["CA-1"]
    assert contract.validation_issues == ()
    assert contract.criteria[0].target_literal is True
    assert cited_tests(contract) == (target,)

    def report(name: str) -> str:
        return (
            "<testsuite>"
            f'<testcase classname="tests.test_a" name="{name}"/>'
            "</testsuite>"
        )

    assert read_report(report("test_case[a b]"), cited_tests(contract)) == (
        CriterionTest(target, "absent"),
    )
    assert read_report(report("test_case[a`b]"), cited_tests(contract)) == (
        CriterionTest(target, "pass"),
    )


@pytest.mark.parametrize("incoming_text", ["Criterio A.", "Criterio A refinado."])
def test_literal_target_survives_merge_with_markdown_same_explicit_id(
    incoming_text: str,
) -> None:
    target = "tests/test_a.py::test_case[a`b]"
    base = parse_planned_criteria(
        _planned_declaration(
            canonical=False,
            rows=_criterion_row(
                canonical=False,
                fields=[
                    ("id", "CA-1"),
                    ("texto", '"Criterio A."'),
                    ("prueba", "existing-test"),
                    ("objetivo", f'"{target}"'),
                ],
            ),
        ),
        source_stage="explore",
    )
    incoming = parse_criteria_markdown(
        f"- [CA-1] {incoming_text} | vehículo: existing-test ({target}) | esencial: sí\n",
        source_stage="plan",
    )
    merged = merge_criteria_contracts(base, incoming)
    assert [criterion.id for criterion in merged.criteria] == ["CA-1"]
    assert merged.criteria[0].criterion == incoming_text
    assert merged.criteria[0].target == target
    assert merged.criteria[0].target_literal is True
    assert cited_tests(merged) == (target,)


def test_protect_criteria_keeps_literal_requirement_for_same_frozen_target() -> None:
    target = "tests/test_a.py::test_case[a`b]"
    terms = parse_terms(
        {
            "version": 2,
            "resultado": "resultado",
            "criterios": [
                {
                    "id": "CA-1",
                    "texto": "Criterio A.",
                    "prueba": "existing-test",
                    "objetivo": target,
                    "esencial": "sí",
                }
            ],
        }
    )
    frozen = EffectiveContract(
        TaskContract(
            source="source",
            key="key",
            title="title",
            terms=terms,
            max_calls=1,
            order="order",
        )
    )
    planned = parse_planned_criteria(
        _planned_declaration(
            canonical=False,
            rows=_criterion_row(
                canonical=False,
                fields=[
                    ("texto", '"Criterio A."'),
                    ("prueba", "existing-test"),
                    ("objetivo", f'"{target}"'),
                ],
            ),
        ),
        source_stage="plan",
    )
    kept, _restored = protect_criteria(frozen, planned)
    assert [criterion.id for criterion in kept.criteria] == ["CA-1"]
    assert kept.criteria[0].target_literal is True
    assert cited_tests(kept) == (target,)


def test_odd_verify_does_not_credit_single_space_test_for_inline_double_space_target(
    tmp_path: Path,
    monkeypatch,
) -> None:
    explorer_output = """SPEC_DECISION: PROCEED
## Allowed edit surfaces
- app.py
- test_app.py

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "El objetivo con dos espacios no se acredita con uno."
      esencial: sí
      prueba: "new-seam-test (test_app.py::test_case[a  b])"
```
"""
    implement_output = (
        "from app import ok\n"
        "import pytest\n\n"
        "@pytest.mark.parametrize('value', [1], ids=['a b'])\n"
        "def test_case(value: int) -> None:\n"
        "    assert ok() and value == 1\n"
    )
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=implement_output,
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.all_checks_passed is True
    assert evidence.criteria is not None
    assert [c.id for c in evidence.criteria.criteria] == ["CA-1"]
    assert evidence.criteria.criteria[0].target == "test_app.py::test_case[a  b]"
    assert evidence.criteria.validation_issues == ()
    assert evidence.criterion_tests == (
        CriterionTest("test_app.py::test_case[a  b]", "absent"),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    by_id = {item.criterion_id: item for item in projection.items}
    assert by_id["CA-1"].state == "absent"


@pytest.mark.parametrize("canonical", [False, True])
def test_odd_verify_rejects_conflicting_inline_and_explicit_targets(
    tmp_path: Path,
    monkeypatch,
    canonical: bool,
) -> None:
    rows = _criterion_row(
        canonical=canonical,
        fields=[
            ("id", "CA-2"),
            ("texto", '"Objetivo inline ausente frente a objetivo presente."'),
            ("prueba", '"new-seam-test (test_app.py::test_ausente)"'),
            ("objetivo", '"test_app.py::test_nuevo"'),
        ],
    ) + _criterion_row(
        canonical=canonical,
        fields=[
            ("id", "CA-3"),
            ("texto", '"Criterio independiente."'),
            ("prueba", "existing-test"),
            ("objetivo", '"test_app.py::test_no_existe_otro"'),
        ],
    )
    explorer_output = (
        "SPEC_DECISION: PROCEED\n"
        "## Allowed edit surfaces\n"
        "- app.py\n"
        "- test_app.py\n\n"
        "- [CA-1] Criterio previo. | vehículo: existing-test "
        "(`test_app.py::test_ok`) | esencial: sí\n\n"
        f"{_planned_declaration(canonical=canonical, rows=rows)}"
    )
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=BASE_TEST_APP,
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.all_checks_passed is True
    assert evidence.criteria is not None
    assert [c.id for c in evidence.criteria.criteria] == ["CA-1", "CA-3"]
    assert [c.target for c in evidence.criteria.criteria] == [
        "test_app.py::test_ok",
        "test_app.py::test_no_existe_otro",
    ]
    assert evidence.criteria.validation_issues
    assert "criteria:validation-issues" in evidence.triggered_risk_rules
    assert evidence.criterion_tests == (
        CriterionTest("test_app.py::test_ok", "pass"),
        CriterionTest("test_app.py::test_no_existe_otro", "pass"),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    assert {item.criterion_id for item in projection.items} == {"CA-1", "CA-3"}


def test_odd_markdown_yaml_conflict_keeps_markdown_criterion_at_verify(
    tmp_path: Path,
    monkeypatch,
) -> None:
    explorer_output = """SPEC_DECISION: PROCEED
## Allowed edit surfaces
- app.py
- test_app.py

- [CA-1] Markdown A. | vehículo: existing-test (`test_app.py::test_ausente`) | esencial: sí

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - id: CA-1
      texto: "Criterio YAML presente."
      prueba: new-seam-test
      objetivo: "test_app.py::test_nuevo"
```
"""
    final, _runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=BASE_TEST_APP,
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert evidence is not None
    assert evidence.criteria is not None
    assert [c.id for c in evidence.criteria.criteria] == ["CA-1"]
    assert evidence.criteria.criteria[0].criterion == "Markdown A."
    assert evidence.criteria.criteria[0].target == "test_app.py::test_ausente"
    assert evidence.criteria.validation_issues
    assert "criteria:validation-issues" in evidence.triggered_risk_rules
    assert evidence.criterion_tests == (
        CriterionTest("test_app.py::test_ausente", "absent"),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    by_id = {item.criterion_id: item for item in projection.items}
    assert by_id["CA-1"].state == "absent"


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("explicit_id", [False, True])
def test_same_output_invalid_markdown_row_keeps_issue_and_reserves_id(
    canonical: bool,
    explicit_id: bool,
) -> None:
    markdown = "\n- [CA-1] A | vehículo: bogus | esencial: sí\n\n"
    fields = [
        ("texto", '"Criterio B."'),
        ("prueba", "new-seam-test"),
        ("objetivo", '"test_app.py::test_nuevo"'),
    ]
    if explicit_id:
        fields.insert(0, ("id", "CA-1"))
    contract = parse_planned_criteria(
        markdown
        + _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == (
        ["CA-1"] if explicit_id else ["CA-2"]
    )
    assert contract.criteria[0].criterion == "Criterio B."
    assert contract.criteria[0].target == "test_app.py::test_nuevo"
    assert any("bogus" in issue for issue in contract.validation_issues)
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize("canonical", [False, True])
def test_rejected_yaml_row_explicit_id_is_reserved_before_auto_assign(
    canonical: bool,
) -> None:
    rejected = _criterion_row(
        canonical=canonical,
        fields=[
            ("id", "CA-1"),
            ("texto", '"Criterio rechazado."'),
            ("prueba", "new-seam-test"),
            ("objetivo", '"tests/test_mod.py::test_case[a\tb]"'),
        ],
    )
    unnamed = _criterion_row(
        canonical=canonical,
        fields=[
            ("texto", '"Criterio válido sin id."'),
            ("prueba", "new-seam-test"),
            ("objetivo", '"test_app.py::test_nuevo"'),
        ],
    )
    contract = parse_planned_criteria(
        _planned_declaration(canonical=canonical, rows=rejected + unnamed),
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == ["CA-2"]
    assert contract.criteria[0].target == "test_app.py::test_nuevo"
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize("gap", ["", "\n", "\n\n"])
def test_consecutive_yaml_blocks_under_heading_are_ambiguous_and_keep_markdown(
    gap: str,
) -> None:
    declaration = (
        "### Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Criterio A."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_a.py::test_a"\n'
        "```\n"
        f"{gap}"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Criterio B."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_b.py::test_b"\n'
        "```\n"
    )
    contract = parse_planned_criteria(
        MARKDOWN_PREVIOUS + declaration,
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == ["CA-1"]
    assert contract.criteria[0].criterion == "Criterio markdown vigente"
    assert contract.criteria[0].target == "tests/test_a.py::test_a"
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


def test_yaml_examples_under_other_headings_do_not_create_ambiguity() -> None:
    text = (
        "### Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Criterio real."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_a.py::test_a"\n'
        "```\n\n"
        "### Example\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Ejemplo ajeno."\n'
        "      prueba: manual-only\n"
        "```\n"
    )
    contract = parse_planned_criteria(text, source_stage="explore")
    assert contract.validation_issues == ()
    assert [criterion.criterion for criterion in contract.criteria] == ["Criterio real."]


def test_merge_between_stages_still_resolves_previous_issue_for_explicit_id() -> None:
    previous = parse_criteria_markdown(
        "- [CA-1] A | vehículo: bogus | esencial: sí\n",
        source_stage="explore",
    )
    refined = parse_planned_criteria(BASE_CRITERION_A, source_stage="plan")
    merged = merge_criteria_contracts(previous, refined)
    assert [criterion.id for criterion in merged.criteria] == ["CA-1"]
    assert merged.criteria[0].criterion == "Criterio A."
    assert merged.validation_issues == ()


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
@pytest.mark.parametrize(
    "literal",
    [
        "a.test.ts::Works.",
        "a.test.ts::Works,",
        "a.test.ts::Works;",
        "`a.test.ts::Works.`",
        "'a.test.ts::Works.'",
        "a.test.ts::Works ",
        " a.test.ts::Works",
        " a.test.ts::Works ",
    ],
)
def test_yaml_identifiers_keep_literal_punctuation_and_quotes(
    canonical: bool,
    field: str,
    literal: str,
) -> None:
    if field == "prueba":
        fields = [
            ("texto", '"Criterio literal."'),
            ("prueba", f'"new-seam-test ({literal})"'),
        ]
    else:
        fields = [
            ("texto", '"Criterio literal."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{literal}"'),
        ]
    contract = parse_planned_criteria(
        _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="explore",
    )
    assert contract.validation_issues == ()
    assert [criterion.target for criterion in contract.criteria] == [literal]


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
@pytest.mark.parametrize("title", ["Works.", "Works,", "Works;", "Works)", "Works ", " Works"])
def test_vitest_receipt_credits_literal_yaml_identifier_exactly(
    canonical: bool,
    field: str,
    title: str,
) -> None:
    target = f"a.test.ts::{title}"
    if field == "prueba":
        fields = [
            ("texto", '"Criterio Vitest literal."'),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
    else:
        fields = [
            ("texto", '"Criterio Vitest literal."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    contract = parse_planned_criteria(
        _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="explore",
    )
    assert [criterion.target for criterion in contract.criteria] == [target]
    assert cited_tests(contract) == (target,)

    def receipt(title: str) -> str:
        return json.dumps(
            {
                "testResults": [
                    {
                        "name": "/r/a.test.ts",
                        "status": "passed",
                        "assertionResults": [
                            {"ancestorTitles": [], "title": title, "status": "passed"}
                        ],
                    }
                ]
            }
        )

    assert read_web_reports([receipt("Works")], cited_tests(contract), ["/r"]) == (
        CriterionTest(target, "absent"),
    )
    assert read_web_reports([receipt(title)], cited_tests(contract), ["/r"]) == (
        CriterionTest(target, "pass"),
    )


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
@pytest.mark.parametrize("name", ["test_a.", "test_a,", "test_a;", "test_a)", "test_a ", " test_a"])
def test_junit_receipt_credits_literal_yaml_pytest_identifier_exactly(
    canonical: bool,
    field: str,
    name: str,
) -> None:
    target = f"tests/test_a.py::{name}"
    if field == "prueba":
        fields = [
            ("texto", '"Criterio pytest literal."'),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
    else:
        fields = [
            ("texto", '"Criterio pytest literal."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    contract = parse_planned_criteria(
        _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="explore",
    )
    assert [criterion.target for criterion in contract.criteria] == [target]
    assert cited_tests(contract) == (target,)

    def report(name: str) -> str:
        return (
            "<testsuite>"
            f'<testcase classname="tests.test_a" name="{name}"/>'
            "</testsuite>"
        )

    assert read_report(report("test_a"), cited_tests(contract)) == (
        CriterionTest(target, "absent"),
    )
    assert read_report(report(name), cited_tests(contract)) == (
        CriterionTest(target, "pass"),
    )


def test_odd_invalid_markdown_row_and_unnamed_yaml_row_keep_issue_and_avoid_ca1(
    tmp_path: Path,
    monkeypatch,
) -> None:
    explorer_output = """SPEC_DECISION: PROCEED
## Allowed edit surfaces
- app.py
- test_app.py

- [CA-1] A | vehículo: bogus | esencial: sí

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Criterio B."
      prueba: new-seam-test
      objetivo: "test_app.py::test_nuevo"
```
"""
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=BASE_TEST_APP,
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.all_checks_passed is True
    assert evidence.criteria is not None
    assert [criterion.id for criterion in evidence.criteria.criteria] == ["CA-2"]
    assert evidence.criteria.criteria[0].criterion == "Criterio B."
    assert evidence.criteria.criteria[0].target == "test_app.py::test_nuevo"
    assert any("bogus" in issue for issue in evidence.criteria.validation_issues)
    assert "criteria:validation-issues" in evidence.triggered_risk_rules
    assert evidence.criterion_tests == (
        CriterionTest("test_app.py::test_nuevo", "pass"),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    by_id = {item.criterion_id: item for item in projection.items}
    assert "CA-1" not in by_id
    assert by_id["CA-2"].state == "pass"
    assert by_id["CA-2"].test == "test_app.py::test_nuevo"


@pytest.mark.parametrize(
    "target_text",
    [
        "(`tests/test_a.py::test_a`)",
        "(tests/test_a.py::test_a.)",
        "('tests/test_a.py::test_a')",
    ],
)
def test_markdown_identifiers_keep_prose_cleanup(target_text: str) -> None:
    contract = parse_criteria_markdown(
        "- [CA-1] Criterio | vehículo: existing-test "
        f"{target_text} | esencial: sí\n",
        source_stage="spec",
    )
    assert contract.validation_issues == ()
    assert [criterion.target for criterion in contract.criteria] == [
        "tests/test_a.py::test_a"
    ]

@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
def test_structured_pytest_target_with_internal_backtick_is_literal(
    canonical: bool,
    field: str,
) -> None:
    target = "tests/test_a.py::test_case[a`b]"
    fields = (
        [
            ("texto", '"Criterio con backtick literal."'),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
        if field == "prueba"
        else [
            ("texto", '"Criterio con backtick literal."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    )
    contract = parse_planned_criteria(
        _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="explore",
    )
    assert contract.validation_issues == ()
    assert cited_tests(contract) == (target,)

    def report(name: str) -> str:
        return (
            "<testsuite>"
            f'<testcase classname="tests.test_a" name="{name}"/>'
            "</testsuite>"
        )

    assert read_report(report("test_case[a b]"), cited_tests(contract)) == (
        CriterionTest(target, "absent"),
    )
    assert read_report(report("test_case[a`b]"), cited_tests(contract)) == (
        CriterionTest(target, "pass"),
    )


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
def test_structured_vitest_target_with_internal_backtick_keeps_full_path(
    canonical: bool,
    field: str,
) -> None:
    target = "web/tests/unit/A.test.ts::Works `here`"
    fields = (
        [
            ("texto", '"Criterio Vitest con backtick literal."'),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
        if field == "prueba"
        else [
            ("texto", '"Criterio Vitest con backtick literal."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    )
    contract = parse_planned_criteria(
        _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="explore",
    )
    assert contract.validation_issues == ()
    assert cited_tests(contract) == (target,)

    def receipt(title: str) -> str:
        return json.dumps(
            {
                "testResults": [
                    {
                        "name": "/r/web/tests/unit/A.test.ts",
                        "status": "passed",
                        "assertionResults": [
                            {"ancestorTitles": [], "title": title, "status": "passed"}
                        ],
                    }
                ]
            }
        )

    assert read_web_reports([receipt("Works")], cited_tests(contract), ["/r"]) == (
        CriterionTest(target, "absent"),
    )
    assert read_web_reports(
        [receipt("Works `here`")], cited_tests(contract), ["/r"]
    ) == (CriterionTest(target, "pass"),)


def test_literal_target_origin_persists_through_evidence_roundtrip() -> None:
    target = "tests/test_a.py::test_case[a`b]"
    contract = parse_planned_criteria(
        _planned_declaration(
            canonical=False,
            rows=_criterion_row(
                canonical=False,
                fields=[
                    ("texto", '"Criterio literal."'),
                    ("prueba", "new-seam-test"),
                    ("objetivo", f'"{target}"'),
                ],
            ),
        ),
        source_stage="explore",
    )
    merged = merge_criteria_contracts(None, contract)
    kept, _restored = protect_criteria(None, merged)
    assert kept.criteria[0].target_literal is True
    assert cited_tests(kept) == (target,)

    wrong_id = "tests/test_a.py::test_case[a b]"
    wrong = replace(
        build_verification_evidence(
            stage_id="verify",
            criteria=kept,
            criterion_tests=(CriterionTest(wrong_id, "pass"),),
        ),
        candidate_digest="0" * 64,
        attempt=1,
    )
    restored_wrong = deserialize_verification_evidence(
        serialize_verification_evidence(wrong)
    )
    assert restored_wrong is not None
    assert restored_wrong.criteria is not None
    assert restored_wrong.criteria.criteria[0].target_literal is True
    assert cited_tests(restored_wrong.criteria) == (target,)
    assert project_criterion_evidence(restored_wrong).items[0].state != "pass"

    exact = replace(
        build_verification_evidence(
            stage_id="verify",
            criteria=kept,
            criterion_tests=(CriterionTest(target, "pass"),),
        ),
        candidate_digest="0" * 64,
        attempt=1,
    )
    restored_exact = deserialize_verification_evidence(
        serialize_verification_evidence(exact)
    )
    assert restored_exact is not None
    assert project_criterion_evidence(restored_exact).items[0].state == "pass"


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
@pytest.mark.parametrize(
    "target",
    [
        "a.test.ts::Works ",
        "a.test.ts:: Works",
        " a.test.ts::Works",
    ],
)
def test_literal_yaml_target_space_edges_survive_evidence_roundtrip(
    canonical: bool,
    field: str,
    target: str,
) -> None:
    fields = (
        [
            ("texto", '"Criterio con espacios literales."'),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
        if field == "prueba"
        else [
            ("texto", '"Criterio con espacios literales."'),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    )
    contract = parse_planned_criteria(
        _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="explore",
    )
    assert contract.validation_issues == ()
    assert [criterion.target for criterion in contract.criteria] == [target]
    assert cited_tests(contract) == (target,)

    path, _, title = target.partition("::")

    def receipt(file_path: str, case_title: str) -> str:
        return json.dumps(
            {
                "testResults": [
                    {
                        "name": f"/r/{file_path}",
                        "status": "passed",
                        "assertionResults": [
                            {
                                "ancestorTitles": [],
                                "title": case_title,
                                "status": "passed",
                            }
                        ],
                    }
                ]
            }
        )

    exact_tests = read_web_reports(
        [receipt(path, title)], cited_tests(contract), ["/r"]
    )
    wrong_tests = read_web_reports(
        [receipt("a.test.ts", "Works")], cited_tests(contract), ["/r"]
    )
    assert exact_tests == (CriterionTest(target, "pass"),)
    assert wrong_tests != exact_tests

    def roundtrip(criterion_tests):
        evidence = replace(
            build_verification_evidence(
                stage_id="verify",
                criteria=contract,
                criterion_tests=criterion_tests,
            ),
            candidate_digest="0" * 64,
            attempt=1,
        )
        restored = deserialize_verification_evidence(
            serialize_verification_evidence(evidence)
        )
        assert restored is not None
        assert restored.criteria is not None
        assert restored.criteria.criteria[0].target == target
        assert restored.criteria.criteria[0].target_literal is True
        return restored

    assert project_criterion_evidence(roundtrip(exact_tests)).items[0].state == "pass"
    assert project_criterion_evidence(roundtrip(wrong_tests)).items[0].state != "pass"


def test_historical_evidence_without_origin_still_uses_prose_extraction() -> None:
    contract = parse_criteria_markdown(
        "- [CA-1] Prosa | vehículo: existing-test "
        "(`./tests/test_a.py::test_a`) | esencial: sí\n",
        source_stage="spec",
    )
    assert contract.criteria[0].target_literal is False
    evidence = replace(
        build_verification_evidence(
            stage_id="verify",
            criteria=contract,
            criterion_tests=(CriterionTest("tests/test_a.py::test_a", "pass"),),
        ),
        candidate_digest="0" * 64,
        attempt=1,
    )
    payload = verification_evidence_to_dict(evidence)
    for item in payload["criteria"]["criteria"]:
        item.pop("target_literal", None)
    restored = deserialize_verification_evidence(json.dumps(payload))
    assert restored is not None
    assert restored.criteria is not None
    assert restored.criteria.criteria[0].target_literal is False
    assert cited_tests(restored.criteria) == ("tests/test_a.py::test_a",)
    assert project_criterion_evidence(restored).items[0].state == "pass"


def test_odd_verify_persists_literal_yaml_backtick_target_exactly(
    tmp_path: Path,
    monkeypatch,
) -> None:
    exact = "test_app.py::test_case[a`b]"
    wrong = "test_app.py::test_case[a b]"
    explorer_output = f"""SPEC_DECISION: PROCEED
## Allowed edit surfaces
- app.py
- test_app.py

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "El backtick interno forma parte del identificador."
      esencial: sí
      prueba: new-seam-test
      objetivo: "{exact}"
    - texto: "El identificador con espacio no acredita el backtick."
      esencial: sí
      prueba: new-seam-test
      objetivo: "{wrong}"
```
"""
    implement_output = (
        "from app import ok\n"
        "import pytest\n\n"
        "@pytest.mark.parametrize('value', [1], ids=['a`b'])\n"
        "def test_case(value: int) -> None:\n"
        "    assert ok() and value == 1\n"
    )
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=implement_output,
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.criteria is not None
    assert [criterion.target_literal for criterion in evidence.criteria.criteria] == [
        True,
        True,
    ]
    assert [criterion.target for criterion in evidence.criteria.criteria] == [exact, wrong]
    assert evidence.criterion_tests == (
        CriterionTest(exact, "pass"),
        CriterionTest(wrong, "absent"),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    by_id = {item.criterion_id: item for item in projection.items}
    assert by_id["CA-1"].state == "pass"
    assert by_id["CA-2"].state == "absent"


def test_odd_verify_keeps_literal_origin_when_markdown_and_unnamed_yaml_deduplicate(
    tmp_path: Path,
    monkeypatch,
) -> None:
    exact = "test_app.py::test_case[a`b]"
    explorer_output = f"""SPEC_DECISION: PROCEED
## Allowed edit surfaces
- app.py
- test_app.py

- [CA-1] Identificador literal. | vehículo: existing-test ({exact}) | esencial: sí

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Identificador literal."
      esencial: sí
      prueba: existing-test
      objetivo: "{exact}"
```
"""
    implement_output = (
        "from app import ok\n"
        "import pytest\n\n"
        "@pytest.mark.parametrize('value', [1], ids=['a b'])\n"
        "def test_case(value: int) -> None:\n"
        "    assert ok() and value == 1\n"
    )
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=implement_output,
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.criteria is not None
    assert [criterion.id for criterion in evidence.criteria.criteria] == ["CA-1"]
    assert [criterion.target for criterion in evidence.criteria.criteria] == [exact]
    assert evidence.criteria.criteria[0].target_literal is True
    assert evidence.criterion_tests == (CriterionTest(exact, "absent"),)
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    assert projection.items[0].state == "absent"


@pytest.mark.parametrize("field", ["prueba", "objetivo"])
def test_odd_verify_preserves_outer_spaces_in_yaml_target(
    tmp_path: Path,
    monkeypatch,
    field: str,
) -> None:
    target = "test_app.py::test_ok "
    fields = (
        [
            ("texto", '"Espacio final literal."'),
            ("esencial", "sí"),
            ("prueba", f'"new-seam-test ({target})"'),
        ]
        if field == "prueba"
        else [
            ("texto", '"Espacio final literal."'),
            ("esencial", "sí"),
            ("prueba", "new-seam-test"),
            ("objetivo", f'"{target}"'),
        ]
    )
    declaration = _planned_declaration(
        canonical=False,
        rows=_criterion_row(canonical=False, fields=fields),
    )
    explorer_output = (
        "SPEC_DECISION: PROCEED\n"
        "## Allowed edit surfaces\n"
        "- app.py\n"
        "- test_app.py\n\n"
        f"{declaration}"
    )
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=BASE_TEST_APP,
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.criteria is not None
    assert [criterion.target for criterion in evidence.criteria.criteria] == [target]
    assert evidence.criteria.criteria[0].target_literal is True
    assert evidence.criterion_tests == (CriterionTest(target, "absent"),)
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    assert projection.items[0].state == "absent"


def test_generated_id_does_not_resolve_previous_issue_in_merge() -> None:
    previous = parse_criteria_markdown(
        "- [CA-1] A | vehículo: bogus | esencial: sí\n",
        source_stage="explore",
    )
    incoming = parse_planned_criteria(
        _planned_declaration(
            canonical=False,
            rows=_criterion_row(
                canonical=False,
                fields=[
                    ("texto", '"Criterio B."'),
                    ("prueba", "new-seam-test"),
                    ("objetivo", '"tests/test_b.py::test_b"'),
                ],
            ),
        ),
        source_stage="explore",
    )
    assert incoming.criteria[0].id == "CA-1"
    assert incoming.criteria[0].auto_id is True
    merged = merge_criteria_contracts(previous, incoming)
    assert [criterion.id for criterion in merged.criteria] == ["CA-1"]
    assert merged.criteria[0].criterion == "Criterio B."
    assert any("bogus" in issue for issue in merged.validation_issues)
    assert merged.auto_merge_veto_reason == "criteria:validation-issues"


def test_odd_discovery_invalid_id_is_reserved_and_keeps_veto(
    tmp_path: Path,
    monkeypatch,
) -> None:
    explorer_output = """SPEC_DECISION: PROCEED
## Allowed edit surfaces
- app.py
- test_app.py

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Criterio B."
      prueba: new-seam-test
      objetivo: "test_app.py::test_nuevo"
```
"""
    final, runner, evidence = _run_odd(
        tmp_path,
        monkeypatch,
        explorer_output=explorer_output,
        implement_output=BASE_TEST_APP,
        context_brief="- [CA-1] A | vehículo: bogus | esencial: sí",
        real_pytest=True,
    )
    assert final.status in (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED)
    assert len(runner.requests) == 3
    assert evidence is not None
    assert evidence.stage_id == "verify"
    assert evidence.criteria is not None
    assert [criterion.id for criterion in evidence.criteria.criteria] == ["CA-2"]
    assert evidence.criteria.criteria[0].criterion == "Criterio B."
    assert evidence.criteria.criteria[0].target == "test_app.py::test_nuevo"
    assert any("bogus" in issue for issue in evidence.criteria.validation_issues)
    assert "criteria:validation-issues" in evidence.triggered_risk_rules
    assert evidence.criterion_tests == (
        CriterionTest("test_app.py::test_nuevo", "pass"),
    )
    projection = project_criterion_evidence(evidence)
    assert projection is not None
    by_id = {item.criterion_id: item for item in projection.items}
    assert "CA-1" not in by_id
    assert by_id["CA-2"].state == "pass"


@pytest.mark.parametrize("opening", ["```contrato:", "```contrato yaml"])
def test_malformed_canonical_opening_is_diagnosed_without_accepting_block(
    opening: str,
) -> None:
    body = (
        f"{opening}\n"
        "version: 2\n"
        "criterios:\n"
        "  - id: CA-9\n"
        '    texto: "Criterio no aceptado."\n'
        "    prueba: existing-test\n"
        '    objetivo: "tests/test_a.py::test_a"\n'
        "```\n"
    )
    contract = parse_planned_criteria(
        MARKDOWN_PREVIOUS + body,
        source_stage="explore",
    )
    assert [criterion.id for criterion in contract.criteria] == ["CA-1"]
    assert contract.criteria[0].criterion == "Criterio markdown vigente"
    assert all(criterion.criterion != "Criterio no aceptado." for criterion in contract.criteria)
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"

    only = parse_planned_criteria(body, source_stage="explore")
    assert only.criteria == ()
    assert only.validation_issues
    assert only.auto_merge_veto_reason == "criteria:validation-issues"

    terms, note = read_block(body)
    assert terms is None
    assert note


def test_malformed_canonical_opening_inside_examples_is_ignored() -> None:
    text = (
        "~~~markdown\n"
        "```contrato:\n"
        "version: 2\n"
        "criterios: []\n"
        "```\n"
        "~~~\n\n"
        "````markdown\n"
        "```contrato yaml\n"
        "version: 2\n"
        "criterios: []\n"
        "```\n"
        "````\n"
    )
    contract = parse_planned_criteria(text, source_stage="explore")
    assert contract.has_content is False
    assert contract.validation_issues == ()


@pytest.mark.parametrize(
    "base_vehicle",
    ["bogus", "existing-test (a.py::test_a)"],
)
def test_same_stage_sources_preserve_issues_and_keep_previous(base_vehicle: str) -> None:
    base = parse_criteria_markdown(
        f"- [CA-1] Criterio A | vehículo: {base_vehicle} | esencial: sí\n",
        source_stage="spec",
    )
    incoming = parse_criteria_markdown(
        "- [CA-1] Criterio B | vehículo: new-seam-test (`b.py::test_b`) | esencial: sí\n",
        source_stage="spec",
    )
    merged = merge_criteria_contracts(base, incoming, same_stage=True)
    assert [criterion.id for criterion in merged.criteria] == ["CA-1"]
    criterion = merged.criteria[0]
    if base_vehicle == "bogus":
        assert criterion.criterion == "Criterio B"
        assert any("bogus" in issue for issue in merged.validation_issues)
    else:
        assert criterion.criterion == "Criterio A"
        assert criterion.target == "a.py::test_a"
        assert any(
            "conflicto" in issue and "anterior" in issue
            for issue in merged.validation_issues
        )
        assert not any("Markdown" in issue for issue in merged.validation_issues)
    assert merged.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize("base_auto", [False, True])
def test_same_stage_generated_id_is_not_an_explicit_conflict(base_auto: bool) -> None:
    auto_contract = parse_planned_criteria(
        _planned_declaration(
            canonical=False,
            rows=_criterion_row(
                canonical=False,
                fields=[
                    ("texto", '"Criterio A."'),
                    ("prueba", "existing-test"),
                    ("objetivo", '"a.py::test_a"'),
                ],
            ),
        ),
        source_stage="spec",
    )
    explicit_contract = parse_criteria_markdown(
        "- [CA-1] Criterio B | vehículo: new-seam-test (`b.py::test_b`) | esencial: sí\n",
        source_stage="spec",
    )
    assert auto_contract.criteria[0].auto_id is True
    base, incoming = (
        (auto_contract, explicit_contract) if base_auto else (explicit_contract, auto_contract)
    )
    merged = merge_criteria_contracts(base, incoming, same_stage=True)
    assert merged.validation_issues == ()
    assert merged.auto_merge_veto_reason is None
    by_id = {criterion.id: criterion for criterion in merged.criteria}
    assert set(by_id) == {"CA-1", "CA-2"}
    assert {(criterion.criterion, criterion.target) for criterion in by_id.values()} == {
        ("Criterio A.", "a.py::test_a"),
        ("Criterio B", "b.py::test_b"),
    }


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("kind", ["literal", "manual"])
def test_same_stage_unnamed_yaml_identical_to_file_criterion_deduplicates(
    canonical: bool,
    kind: str,
) -> None:
    if kind == "literal":
        target = "a.py::test_case[a`b]"
        explicit = parse_criteria_markdown(
            f"- [CA-1] Criterio literal | vehículo: existing-test ({target}) | esencial: sí\n\n"
            "### Registro de Cobertura Pendiente\n- Observación compartida.\n",
            source_stage="spec",
        )
        fields = [
            ("texto", '"Criterio literal"'),
            ("prueba", "existing-test"),
            ("objetivo", f'"{target}"'),
        ]
        expected_pending = ("Observación compartida.",)
    else:
        explicit = parse_criteria_markdown(
            "- [CA-1] Criterio manual | vehículo: manual-only | esencial: sí\n\n"
            "### Registro de Cobertura Pendiente\n- Revisión manual fuera de suite.\n",
            source_stage="spec",
        )
        fields = [
            ("texto", '"Criterio manual"'),
            ("prueba", "manual-only"),
            ("objetivo", '""'),
        ]
        expected_pending = (
            "Revisión manual fuera de suite.",
            "CA-1: Criterio manual",
        )
    auto = parse_planned_criteria(
        _planned_declaration(
            canonical=canonical,
            rows=_criterion_row(canonical=canonical, fields=fields),
        ),
        source_stage="spec",
        reserved_ids=["CA-1"],
    )
    assert [criterion.id for criterion in auto.criteria] == ["CA-2"]
    assert auto.criteria[0].auto_id is True
    merged = merge_criteria_contracts(auto, explicit, same_stage=True)
    assert [criterion.id for criterion in merged.criteria] == ["CA-1"]
    assert merged.criteria[0].criterion == explicit.criteria[0].criterion
    assert merged.criteria[0].target == explicit.criteria[0].target
    if kind == "literal":
        assert merged.criteria[0].target_literal is True
    assert merged.validation_issues == ()
    assert merged.pending_coverage == expected_pending


@pytest.mark.parametrize("scenario", ["conflict", "invalid", "identical"])
def test_same_stage_worktree_files_use_shared_rule(
    tmp_path: Path,
    scenario: str,
) -> None:
    first_spec = tmp_path / "specs/01-first/spec.md"
    second_spec = tmp_path / "specs/02-second/spec.md"
    first_spec.parent.mkdir(parents=True)
    second_spec.parent.mkdir(parents=True)
    valid_line = (
        "- [CA-1] Criterio A | vehículo: existing-test (`a.py::test_a`) | esencial: sí\n"
    )
    first_line = {
        "conflict": valid_line,
        "invalid": "- [CA-1] Criterio A | vehículo: bogus | esencial: sí\n",
        "identical": valid_line,
    }[scenario]
    second_line = (
        "- [CA-1] Criterio A | vehículo: existing-test (`a.py::test_a`) | esencial: sí\n"
        if scenario == "identical"
        else "- [CA-1] Criterio B | vehículo: new-seam-test (`b.py::test_b`) | esencial: sí\n"
    )
    first_spec.write_text(first_line, encoding="utf-8")
    second_spec.write_text(second_line, encoding="utf-8")
    contract = extract_criteria_from_worktree(
        tmp_path,
        changed_files=["specs/01-first/spec.md", "specs/02-second/spec.md"],
        stage_id="spec",
    )
    assert contract is not None
    assert [criterion.id for criterion in contract.criteria] == ["CA-1"]
    criterion = contract.criteria[0]
    if scenario == "identical":
        assert criterion.criterion == "Criterio A"
        assert contract.validation_issues == ()
        assert contract.auto_merge_veto_reason is None
    elif scenario == "invalid":
        assert criterion.criterion == "Criterio B"
        assert any("bogus" in issue for issue in contract.validation_issues)
        assert contract.auto_merge_veto_reason == "criteria:validation-issues"
    else:
        assert criterion.criterion == "Criterio A"
        assert any("conflicto" in issue for issue in contract.validation_issues)
        assert contract.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize("canonical", [False, True])
@pytest.mark.parametrize("field", ["prueba", "objetivo"])
@pytest.mark.parametrize("at_end", [False, True])
@pytest.mark.parametrize("modifier", ["|", "|-"])
def test_fenced_block_scalar_keeps_final_newline_for_yaml_validation(
    canonical: bool,
    field: str,
    at_end: bool,
    modifier: str,
) -> None:
    target = "a.py::test_a"
    base = "  " if canonical else "    "
    continuation = base + "    "
    field_content = f"new-seam-test ({target})" if field == "prueba" else target
    other_fields = [("texto", '"Criterio con bloque escalar."')]
    if field == "prueba":
        other_fields.append(("esencial", "sí"))
    else:
        other_fields.append(("prueba", "new-seam-test"))
    block = ("__block__", "")
    fields = [*other_fields, block] if at_end else [*other_fields[:1], block, *other_fields[1:]]
    lines: list[str] = []
    for index, (key, value) in enumerate(fields):
        prefix = f"{base}- " if index == 0 else f"{base}  "
        if key == "__block__":
            lines.append(f"{prefix}{field}: {modifier}\n")
            lines.append(f"{continuation}{field_content}\n")
        else:
            lines.append(f"{prefix}{key}: {value}\n")
    contract = parse_planned_criteria(
        _planned_declaration(canonical=canonical, rows="".join(lines)),
        source_stage="explore",
    )
    if modifier == "|":
        assert contract.criteria == ()
        assert any(field in issue for issue in contract.validation_issues)
        assert contract.auto_merge_veto_reason == "criteria:validation-issues"
    else:
        assert contract.validation_issues == ()
        assert [criterion.target for criterion in contract.criteria] == [target]
        assert cited_tests(contract) == (target,)


TASK_16CC6F28EC_EXPLORE_OUTPUT = (
    "### 4. Criteria Verification Contract\n"
    "\n"
    "```yaml\n"
    "contrato:\n"
    "  criterios:\n"
    "    - id: CA-1\n"
    "      esencial: sí\n"
    '      texto: "El único límite es el de llamadas por tarea, 10 por defecto y configurable '
    "desde los ajustes de la web. No hay límite mensual ni bolsa de experimentos, y Discovery "
    'no descuenta de la tarea."\n'
    "      prueba: new-seam-test\n"
    '      objetivo: "tests/test_budget_policy.py::'
    'test_single_task_call_limit_default_web_setting_and_discovery_excluded"\n'
    "    - id: CA-2\n"
    "      esencial: sí\n"
    '      texto: "Al agotar las llamadas, la tarea queda en pausa sin iniciar otro agente, '
    'conserva su trabajo y muestra las usadas y lo que falta."\n'
    "      prueba: new-seam-test\n"
    '      objetivo: "tests/test_call_budget_runners.py::'
    'test_exhausted_calls_pauses_task_preserving_work_and_reporting_usage"\n'
    "    - id: CA-3\n"
    "      esencial: sí\n"
    '      texto: "Continuar desde la web amplía y reanuda en un solo paso desde la etapa '
    "pendiente. Repetir la petición no amplía dos veces y un agente o bot no puede "
    'hacerlo."\n'
    "      prueba: new-seam-test\n"
    '      objetivo: "tests/test_web_api.py::'
    'test_web_continue_extends_resumes_idempotently_and_blocks_bots"\n'
    "    - id: CA-4\n"
    "      esencial: sí\n"
    '      texto: "La pausa por rechazos repetidos usa la misma pantalla, sin pedir un número, '
    'y continuar nunca falla al momento por falta de llamadas."\n'
    "      prueba: new-seam-test\n"
    '      objetivo: "tests/test_review_breaker.py::'
    'test_review_pause_continue_allows_one_correction_and_tops_up_calls"\n'
    "    - id: CA-5\n"
    "      esencial: sí\n"
    '      texto: "Una configuración con los campos antiguos sigue cargando y las tareas '
    'anteriores se pueden leer y continuar."\n'
    "      prueba: new-seam-test\n"
    '      objetivo: "tests/test_sqlite_budget.py::'
    'test_legacy_config_and_tasks_load_and_continue"\n'
    "    - id: CA-UI-375\n"
    "      esencial: no\n"
    '      texto: "La pantalla del Hilo en pausa y los ajustes de llamadas se muestran '
    "correctamente en móvil de 375 px sin botones que fallen por falta de "
    'llamadas."\n'
    "      prueba: visual-check\n"
    '      objetivo: "web/tests/e2e/call-budget.spec.ts::'
    'call budget: mobile 375px pause and continue"\n'
    "```\n"
    "\n"
    "#### Registro de Cobertura Pendiente\n"
    "- **Chat regression guard**: `tests/test_chat_budget.py` (existing-test) must remain green "
    "after removing monthly/experiment task caps so chat keeps its current behavior.\n"
    "- **UI seam tests**: Add unit/Playwright checks in `web/tests/unit/TaskRetry.test.tsx`, "
    "`web/tests/e2e/call-budget.spec.ts`, and `web/tests/e2e/review-pause.spec.ts` covering the "
    "unified pause screen, absence of monthly/experiment labels and correction-count selector, "
    "and 375 px viewport. No `manual-only` criteria required.\n"
)


def test_task_16cc6f28ec_numbered_heading_preserves_all_criteria_and_targets() -> None:
    payload = {
        "source": "item",
        "key": "bl-843bac7388",
        "title": "Un único límite de llamadas por tarea, con continuar desde la web",
        "terms": {
            "version": 2,
            "resultado": "Un único límite de llamadas por tarea.",
            "criterios": [
                {
                    "id": "CA-1",
                    "texto": (
                        "El único límite es el de llamadas por tarea, 10 por defecto y "
                        "configurable desde los ajustes de la web. No hay límite mensual ni "
                        "bolsa de experimentos, y Discovery no descuenta de la tarea."
                    ),
                    "prueba": "new-seam-test",
                    "objetivo": "",
                    "esencial": True,
                },
                {
                    "id": "CA-2",
                    "texto": (
                        "Al agotar las llamadas, la tarea queda en pausa sin iniciar otro "
                        "agente, conserva su trabajo y muestra las usadas y lo que falta."
                    ),
                    "prueba": "new-seam-test",
                    "objetivo": "",
                    "esencial": True,
                },
                {
                    "id": "CA-3",
                    "texto": (
                        "Continuar desde la web amplía y reanuda en un solo paso desde la "
                        "etapa pendiente. Repetir la petición no amplía dos veces y un "
                        "agente o bot no puede hacerlo."
                    ),
                    "prueba": "new-seam-test",
                    "objetivo": "",
                    "esencial": True,
                },
                {
                    "id": "CA-4",
                    "texto": (
                        "La pausa por rechazos repetidos usa la misma pantalla, sin pedir un "
                        "número, y continuar nunca falla al momento por falta de llamadas."
                    ),
                    "prueba": "new-seam-test",
                    "objetivo": "",
                    "esencial": True,
                },
                {
                    "id": "CA-5",
                    "texto": (
                        "Una configuración con los campos antiguos sigue cargando y las "
                        "tareas anteriores se pueden leer y continuar."
                    ),
                    "prueba": "new-seam-test",
                    "objetivo": "",
                    "esencial": True,
                },
            ],
            "decisiones": [],
            "alcance": {"permitir": ["src/compass_factory", "tests"], "prohibir": []},
            "dependencias": [],
        },
        "max_calls": 10,
        "order": "",
        "publish": True,
        "base_branch": "master",
        "automatic_merge": False,
        "shown": True,
        "notes": [],
        "origin": "",
        "confirmation": None,
        "version": 2,
    }
    draft = load_contract(json.dumps(payload))
    assert draft is not None
    payload["confirmation"] = {
        "by": "web:operator",
        "at": "2027-01-01T17:19:07.097145+00:00",
        "digest": draft.digest,
        "source_rev": "1a0f19b2beb2ca78036d6b36f4f5896116a3661ca7a196f10fd68de499f37021",
    }
    agreed = effective_contract(json.dumps(payload), [])
    assert agreed is not None
    assert agreed.original.confirmed is True
    existing, _ = protect_criteria(agreed, CriteriaContract())
    assert [c.id for c in existing.criteria] == ["CA-1", "CA-2", "CA-3", "CA-4", "CA-5"]
    expected_targets = [
        "tests/test_budget_policy.py::"
        "test_single_task_call_limit_default_web_setting_and_discovery_excluded",
        "tests/test_call_budget_runners.py::"
        "test_exhausted_calls_pauses_task_preserving_work_and_reporting_usage",
        "tests/test_web_api.py::"
        "test_web_continue_extends_resumes_idempotently_and_blocks_bots",
        "tests/test_review_breaker.py::"
        "test_review_pause_continue_allows_one_correction_and_tops_up_calls",
        "tests/test_sqlite_budget.py::test_legacy_config_and_tasks_load_and_continue",
    ]
    parsed = parse_planned_criteria(
        TASK_16CC6F28EC_EXPLORE_OUTPUT,
        source_stage="explore",
        available_invariants={"queue-dependencies"},
        reserved_ids={c.id for c in existing.criteria},
    )
    merged, protect_notes = protect_criteria(agreed, merge_criteria_contracts(existing, parsed))
    assert merged.validation_issues == ()
    assert protect_notes == ()
    assert [c.id for c in merged.criteria] == [
        "CA-1",
        "CA-2",
        "CA-3",
        "CA-4",
        "CA-5",
        "CA-UI-375",
    ]
    for criterion, target in zip(merged.criteria[:5], expected_targets, strict=True):
        assert criterion.source_stage == "explore"
        assert criterion.target_literal is True
        assert criterion.target == target
    ui = merged.criteria[5]
    assert ui.vehicle_kind == VerificationVehicleKind.VISUAL_CHECK
    assert ui.essential is False
    assert ui.target_literal is True
    assert ui.target == (
        "web/tests/e2e/call-budget.spec.ts::call budget: mobile 375px pause and continue"
    )
    assert cited_tests(merged) == tuple(expected_targets)

    repeated = parse_planned_criteria(
        TASK_16CC6F28EC_EXPLORE_OUTPUT,
        source_stage="explore",
        available_invariants={"queue-dependencies"},
        reserved_ids={c.id for c in merged.criteria},
    )
    merged_twice, notes_twice = protect_criteria(agreed, merge_criteria_contracts(merged, repeated))
    assert merged_twice.validation_issues == ()
    assert notes_twice == ()
    assert len(merged_twice.criteria) == 6


@pytest.mark.parametrize(
    "heading",
    [
        "### 4. Criteria Verification Contract",
        "### 6. Criteria Verification Contract",
        "## 4.1. Criteria Verification Contract:",
        "#### 4) Criteria Verification Contract",
        "### 4 Criteria Verification Contract",
        "### 4. criteria verification contract",
    ],
)
def test_numbered_criteria_verification_contract_headings_parse_yaml(heading: str) -> None:
    text = (
        f"{heading}\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Criterio numerado."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_a.py::test_a"\n'
        "```\n"
    )
    contract = parse_planned_criteria(text, source_stage="explore")
    assert contract.validation_issues == ()
    assert [c.id for c in contract.criteria] == ["CA-1"]
    assert contract.criteria[0].target_literal is True
    assert contract.criteria[0].target == "tests/test_a.py::test_a"


def test_numbered_example_and_non_matching_headings_are_ignored() -> None:
    text = (
        "### 4. Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Criterio real."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_a.py::test_a"\n'
        "```\n\n"
        "### 4. Example\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Ejemplo numerado."\n'
        "      prueba: manual-only\n"
        "```\n\n"
        "### Example: Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Prefijo ajeno."\n'
        "      prueba: manual-only\n"
        "```\n\n"
        "### Criteria Verification Contract Example\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Sufijo ajeno."\n'
        "      prueba: manual-only\n"
        "```\n\n"
        "### 4. Example: Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Prefijo numerado ajeno."\n'
        "      prueba: manual-only\n"
        "```\n\n"
        "### 4. Criteria Verification Contract Example\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Sufijo numerado ajeno."\n'
        "      prueba: manual-only\n"
        "```\n\n"
        "### ٤. Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Digito no ASCII."\n'
        "      prueba: manual-only\n"
        "```\n\n"
        "4. Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Sin almohadilla."\n'
        "      prueba: manual-only\n"
        "```\n\n"
        "~~~\n"
        "### 4. Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Dentro de tilde."\n'
        "      prueba: manual-only\n"
        "```\n"
        "~~~\n\n"
        "````\n"
        "### 4. Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Dentro de cerca larga."\n'
        "      prueba: manual-only\n"
        "```\n"
        "````\n"
    )
    contract = parse_planned_criteria(text, source_stage="explore")
    assert contract.validation_issues == ()
    assert [c.criterion for c in contract.criteria] == ["Criterio real."]


@pytest.mark.parametrize(
    "declaration",
    [
        "### 4. Criteria Verification Contract\n```contrato\nversion: 2\ncriterios:\n"
        '  - texto: "Criterio canónico numerado."\n'
        "    prueba: existing-test\n"
        '    objetivo: "tests/test_a.py::test_a"\n```\n',
        "### 4. Criteria Verification Contract\n"
        "- [CA-1] Criterio markdown numerado | vehículo: existing-test "
        "(`tests/test_a.py::test_a`) | esencial: sí\n",
    ],
)
def test_numbered_heading_with_single_contrato_or_markdown_has_no_spurious_issue(
    declaration: str,
) -> None:
    contract = parse_planned_criteria(declaration, source_stage="explore")
    assert contract.validation_issues == ()
    assert [c.id for c in contract.criteria] == ["CA-1"]


def test_two_numbered_declarations_are_ambiguous_and_keep_markdown() -> None:
    declaration = (
        "### 4. Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Criterio A."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_a.py::test_a"\n'
        "```\n\n"
        "### 5. Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        '    - texto: "Criterio B."\n'
        "      prueba: existing-test\n"
        '      objetivo: "tests/test_b.py::test_b"\n'
        "```\n"
    )
    contract = parse_planned_criteria(
        MARKDOWN_PREVIOUS + declaration,
        source_stage="explore",
    )
    assert [c.id for c in contract.criteria] == ["CA-1"]
    assert contract.criteria[0].criterion == "Criterio markdown vigente"
    assert contract.criteria[0].target == "tests/test_a.py::test_a"
    assert contract.validation_issues
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"


def test_numbered_heading_trailing_whitespace_is_linear_time() -> None:
    text = f"### 4. Criteria Verification Contract{' ' * 20_000}X\n"
    started = time.perf_counter()
    contract = parse_planned_criteria(text, source_stage="explore")
    elapsed = time.perf_counter() - started
    assert contract.criteria == ()
    assert elapsed < 0.5
