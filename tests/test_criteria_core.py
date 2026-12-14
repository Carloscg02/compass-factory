"""Tests for closed verification vehicles, criteria parser, merger, and prompt formatters."""

from __future__ import annotations

from pathlib import Path

import pytest

from compass_factory.core.criteria import (
    CriteriaContractError,
    extract_criteria_from_context_brief,
    extract_criteria_from_worktree,
    format_criteria_prompt_context,
    format_discovery_invariants_context,
    merge_criteria_contracts,
    parse_criteria_markdown,
    parse_verification_vehicle,
)
from compass_factory.core.models import (
    AcceptanceScenario,
    VerificationVehicleKind,
)


def test_parse_verification_vehicle_closed_vocabulary() -> None:
    assert parse_verification_vehicle("existing-test") == (
        VerificationVehicleKind.EXISTING_TEST,
        "existing-test",
        None,
    )
    assert parse_verification_vehicle("  New-Seam-Test ") == (
        VerificationVehicleKind.NEW_SEAM_TEST,
        "new-seam-test",
        None,
    )
    assert parse_verification_vehicle("visual-check") == (
        VerificationVehicleKind.VISUAL_CHECK,
        "visual-check",
        None,
    )
    assert parse_verification_vehicle("manual-only") == (
        VerificationVehicleKind.MANUAL_ONLY,
        "manual-only",
        None,
    )
    assert parse_verification_vehicle(
        "invariant:queue-dependencies",
        available_invariants={"queue-dependencies", "deploy"},
    ) == (
        VerificationVehicleKind.INVARIANT,
        "invariant:queue-dependencies",
        "queue-dependencies",
    )

    with pytest.raises(CriteriaContractError):
        parse_verification_vehicle("")
    with pytest.raises(CriteriaContractError):
        parse_verification_vehicle("llm-judge")
    with pytest.raises(CriteriaContractError):
        parse_verification_vehicle("invariant:")
    with pytest.raises(CriteriaContractError):
        parse_verification_vehicle("invariant:bad id")
    with pytest.raises(CriteriaContractError):
        parse_verification_vehicle(
            "invariant:non-existent",
            available_invariants={"queue-dependencies"},
        )
    with pytest.raises(CriteriaContractError):
        parse_verification_vehicle("invariant:queue-dependencies", available_invariants=())


def test_parse_criteria_markdown_brief_bullets_and_metadata() -> None:
    brief = """
    Title: Filtrar tareas por estado en backlog

    ## Criterios de Aceptación
    - Criterio (`CA-1`): Al filtrar el backlog se muestran solo las tareas abiertas.
      Vehículo: new-seam-test (`tests/test_backlog.py::test_filter_open`)
      Esencial: sí
    - Criterio (`CA-2`): La cola respeta dependencias tras reiniciar.
      Vehículo: `invariant:queue-dependencies`
      Esencial: si
    - Criterio (`CA-3`): Copiar resumen legible para móvil.
      Vehículo: manual-only
      Esencial: no
      Cobertura pendiente: Revisar legibilidad subjetiva en pantalla pequeña.
    """
    contract = parse_criteria_markdown(
        brief,
        source_stage="discovery",
        available_invariants={"queue-dependencies"},
    )
    assert contract.has_content is True
    assert contract.source_stage == "discovery"
    assert contract.validation_issues == ()
    assert len(contract.criteria) == 3

    ca1, ca2, ca3 = contract.criteria
    assert ca1.id == "CA-1"
    assert ca1.criterion == "Al filtrar el backlog se muestran solo las tareas abiertas."
    assert ca1.vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert ca1.target == "tests/test_backlog.py::test_filter_open"
    assert ca1.essential is True

    assert ca2.id == "CA-2"
    assert ca2.vehicle_kind is VerificationVehicleKind.INVARIANT
    assert ca2.invariant_id == "queue-dependencies"
    assert ca2.essential is True

    assert ca3.id == "CA-3"
    assert ca3.vehicle_kind is VerificationVehicleKind.MANUAL_ONLY
    assert ca3.essential is False
    assert ca3.pending_coverage == "Revisar legibilidad subjetiva en pantalla pequeña."

    # Only CA-3 is manual-only and it is explicitly non-essential.
    assert contract.has_essential_manual_only is False
    assert contract.auto_merge_veto_reason is None
    assert "Revisar legibilidad subjetiva en pantalla pequeña." in contract.pending_coverage


def test_parse_criteria_markdown_essential_manual_only_and_pending_section() -> None:
    text = """
    ## Acceptance Criteria
    - [CA-1] Validar propagación DNS real en VPS | vehículo: manual-only | esencial: sí
    - [CA-2] Healthcheck responde 200 OK | vehículo: existing-test (tests/test_h.py) | esencial: si

    ## Registro de Cobertura Pendiente
    - DNS real fuera del sandbox aislado de CI.
    """
    contract = parse_criteria_markdown(text, source_stage="spec")
    assert len(contract.criteria) == 2
    assert contract.has_essential_manual_only is True
    assert contract.auto_merge_veto_reason == "criteria:essential-manual-only"
    assert "DNS real fuera del sandbox aislado de CI." in contract.pending_coverage
    assert any("CA-1" in item for item in contract.pending_coverage)


def test_parse_criteria_markdown_supports_table_and_heading_sublists() -> None:
    markdown = """
    ```markdown
    - [CA-99] Ejemplo en bloque de código | vehículo: bogus-example | esencial: sí
    ```

    | ID | Criterio | Vehículo | Objetivo | Esencial | Cobertura |
    | --- | --- | --- | --- | --- | --- |
    | CA-1 | El banner muestra estado en móvil | visual-check | [capture:recibo-movil] | sí | |
    | CA-2 | Rechaza payloads inválidos | existing-test | tests/test_api.py | no | Ninguna |

    - **CA-3** Respeta orden tras reinicio:
      - Vehículo: new-seam-test
      - Objetivo: tests/test_restart.py::test_order
      - Esencial: sí

    ### Registro de Cobertura Pendiente
    - Ninguna
    """
    contract = parse_criteria_markdown(markdown, source_stage="explore")
    assert contract.validation_issues == ()
    assert len(contract.criteria) == 3
    assert contract.criteria[0].id == "CA-1"
    assert contract.criteria[0].vehicle_kind is VerificationVehicleKind.VISUAL_CHECK
    assert contract.criteria[0].target == "[capture:recibo-movil]"
    assert contract.criteria[0].essential is True
    assert contract.criteria[1].id == "CA-2"
    assert contract.criteria[1].vehicle_kind is VerificationVehicleKind.EXISTING_TEST
    assert contract.criteria[1].essential is False
    assert contract.criteria[2].id == "CA-3"
    assert contract.criteria[2].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert contract.criteria[2].target == "tests/test_restart.py::test_order"
    assert contract.pending_coverage == ()


def test_parse_criteria_markdown_flags_or_raises_on_invalid_or_unknown_invariant() -> None:
    bad_text = """
    - [CA-1] Comprobar algo | vehículo: llm-judge | esencial: sí
    - [CA-2] Verificar cola | vehículo: invariant:unknown-eval | esencial: sí
    - [CA-3] Test válido | vehículo: new-seam-test | esencial: sí
    """
    with pytest.raises(CriteriaContractError):
        parse_criteria_markdown(
            bad_text,
            source_stage="spec",
            available_invariants={"queue-dependencies"},
            strict=True,
        )

    contract = parse_criteria_markdown(
        bad_text,
        source_stage="spec",
        available_invariants={"queue-dependencies"},
        strict=False,
    )
    assert len(contract.validation_issues) == 2
    assert any("llm-judge" in issue for issue in contract.validation_issues)
    assert any("invariant:unknown-eval" in issue for issue in contract.validation_issues)
    assert contract.auto_merge_veto_reason == "criteria:validation-issues"
    assert [item.id for item in contract.criteria] == ["CA-3"]


def test_parse_criteria_markdown_ignores_legacy_unstructured_text() -> None:
    contract = parse_criteria_markdown(
        "Title: Arreglar errata en README\nActualizar ayuda de CLI y comentarios.",
        source_stage="discovery",
    )
    assert contract.has_content is False
    assert contract.criteria == ()
    assert contract.pending_coverage == ()
    assert contract.validation_issues == ()
    assert contract.has_essential_manual_only is False


def test_merge_criteria_contracts_refines_discovery_criteria_by_id() -> None:
    discovery = parse_criteria_markdown(
        """
        - [CA-1] Verificar cálculo fiscal | vehículo: manual-only | esencial: sí
        - [CA-2] Mantener CLI compatible | vehículo: existing-test | esencial: sí
        """,
        source_stage="discovery",
    )
    planner = parse_criteria_markdown(
        """
        - Criterio (`CA-1`): Verificar cálculo fiscal exacto.
          Vehículo: new-seam-test (`tests/test_tax.py::test_fiscal`)
          Esencial: sí
        - Criterio (`CA-3`): Mostrar recibo legible.
          Vehículo: visual-check (`[capture:tax-view]`)
          Esencial: no
        """,
        source_stage="spec",
    )
    merged = merge_criteria_contracts(discovery, planner)
    assert merged.source_stage == "spec"
    assert [item.id for item in merged.criteria] == ["CA-1", "CA-2", "CA-3"]
    assert merged.criteria[0].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert merged.criteria[0].target == "tests/test_tax.py::test_fiscal"
    assert merged.has_essential_manual_only is False


def test_extract_criteria_from_worktree_reads_only_changed_spec_files(tmp_path: Path) -> None:
    old_spec = tmp_path / "specs/01-old/spec.md"
    old_spec.parent.mkdir(parents=True)
    old_spec.write_text(
        "- [CA-99] Antiguo | vehículo: manual-only | esencial: sí\n",
        encoding="utf-8",
    )

    new_spec = tmp_path / "specs/25-demo/spec.md"
    new_spec.parent.mkdir(parents=True)
    new_spec.write_text(
        "- [CA-1] Nuevo contrato | vehículo: new-seam-test (`tests/test_demo.py`) | esencial: sí\n",
        encoding="utf-8",
    )

    contract = extract_criteria_from_worktree(
        tmp_path,
        changed_files=["src/app.py", "specs/25-demo/spec.md", "../outside/spec.md"],
        stage_id="spec",
    )
    assert contract is not None
    assert [item.id for item in contract.criteria] == ["CA-1"]


def test_formatters_for_invariants_and_stage_roles() -> None:
    empty_ctx = format_discovery_invariants_context(())
    assert "No external invariants" in empty_ctx
    assert "invariant:<id>" in empty_ctx

    scenarios = (
        AcceptanceScenario(
            id="queue-dependencies",
            criterion="Respects dependency order",
            command="/opt/evals/queue",
            expected_stdout="ok",
        ),
        AcceptanceScenario(
            id="deploy",
            criterion="Preserves witness",
            command="/opt/evals/deploy",
            expected_stdout="ok",
            on_request=True,
        ),
    )
    inv_ctx = format_discovery_invariants_context(scenarios)
    assert "invariant:queue-dependencies" in inv_ctx
    assert "invariant:deploy" in inv_ctx
    assert "[eval:deploy]" in inv_ctx

    contract = parse_criteria_markdown(
        """
        - [CA-1] Sin prueba automática | vehículo: manual-only | esencial: sí
        - [CA-2] Cola determinista | vehículo: invariant:queue-dependencies | esencial: sí
        """,
        source_stage="spec",
        available_invariants={"queue-dependencies"},
    )
    auditor_ctx = format_criteria_prompt_context(contract, auditor=True, stage_role="auditor")
    assert "CA-1" in auditor_ctx
    assert "manual-only" in auditor_ctx
    assert "auto-merge" in auditor_ctx.lower()
    assert "invariant:queue-dependencies" in auditor_ctx


def test_parse_criteria_markdown_supports_repo_spec_styles_and_qualified_ninguna() -> None:
    repo_spec_style = """
    ## 3. Criterios de Aceptación Observables

    - **CA-1 · Vocabulario cerrado y plantillas `workflows/*.yaml`**
      - **Criterio**: Valida los 5 vehículos cerrados.
      - **Vehículo**: `new-seam-test` (`tests/test_criteria_core.py`)
      - **Esencial**: `sí`

    ### CA-2: Parseo de encabezados y puntuación final
    - Soporta formato histórico de Spec 24.
    - **Vehículo**: `new-seam-test`.

    ### Registro de Cobertura Pendiente
    - Ninguna en el alcance de Spec 25: todos cubiertos.
    """
    contract = parse_criteria_markdown(repo_spec_style, source_stage="spec")
    assert contract.validation_issues == ()
    assert [c.id for c in contract.criteria] == ["CA-1", "CA-2"]
    assert contract.criteria[0].criterion == "Valida los 5 vehículos cerrados."
    assert contract.criteria[0].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert contract.criteria[0].target == "tests/test_criteria_core.py"
    assert contract.criteria[0].essential is True
    assert contract.criteria[1].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert "encabezados" in contract.criteria[1].criterion
    assert contract.pending_coverage == ()


def test_extract_criteria_from_context_brief_ignores_stale_conversation_and_dedups() -> None:
    synthesized_brief = """Initial Idea:
Filtrar tareas

Latest Structured Brief:
Title: Filtrar tareas
- [CA-1] Filtrar por estado | vehículo: new-seam-test (`tests/test_b.py`) | esencial: sí

Discovery Conversation:
[assistant]: Propuesta inicial
Title: Filtrar tareas
- [CA-1] Filtrar por estado | vehículo: manual-only | esencial: sí
[user]: Usa un test en seam mejor.
"""
    contract = extract_criteria_from_context_brief(synthesized_brief)
    assert len(contract.criteria) == 1
    assert contract.criteria[0].vehicle_kind is VerificationVehicleKind.NEW_SEAM_TEST
    assert contract.has_essential_manual_only is False

    dup_doc = """
    - [CA-1] Primer borrador | vehículo: manual-only | esencial: sí
    - [CA-1] Versión revisada | vehículo: existing-test | esencial: sí
    """
    deduped = parse_criteria_markdown(dup_doc, source_stage="spec")
    assert len(deduped.criteria) == 1
    assert deduped.criteria[0].vehicle_kind is VerificationVehicleKind.EXISTING_TEST
    assert deduped.has_essential_manual_only is False


def test_merge_criteria_contracts_clears_stale_explicit_pending_coverage() -> None:
    base = parse_criteria_markdown(
        """
        - Criterio (`CA-1`): Verificar DNS
          Vehículo: manual-only
          Esencial: sí
          Cobertura pendiente: Requiere DNS manual en VPS.
        """,
        source_stage="discovery",
    )
    assert base.pending_coverage == ("Requiere DNS manual en VPS.",)
    incoming = parse_criteria_markdown(
        """
        - Criterio (`CA-1`): Verificar DNS en doble local
          Vehículo: new-seam-test (`tests/test_dns.py`)
          Esencial: sí
        """,
        source_stage="spec",
    )
    merged = merge_criteria_contracts(base, incoming)
    assert merged.has_essential_manual_only is False
    assert merged.pending_coverage == ()


def test_merge_clears_section_pending_notes_and_numbered_headers_and_ningun() -> None:
    discovery = parse_criteria_markdown(
        """
        - [CA-1] Cambio DNS | vehículo: manual-only | esencial: sí
        - [CA-2]  | vehículo: manual-only | esencial: sí

        ## 4. Registro de Cobertura Pendiente
        - CA-1: DNS público fuera del entorno aislado.
        - SLA externo fuera de CI.
        """,
        source_stage="discovery",
    )
    assert "CA-1: DNS público fuera del entorno aislado." in discovery.pending_coverage
    assert "CA-2" in discovery.pending_coverage
    assert "SLA externo fuera de CI." in discovery.pending_coverage

    planner = parse_criteria_markdown(
        """
        - [CA-1] Cambio DNS | vehículo: new-seam-test (tests/test_dns.py) | esencial: sí
        - [CA-2] Flujo restaurado | vehículo: existing-test | esencial: sí
        """,
        source_stage="spec",
    )
    merged = merge_criteria_contracts(discovery, planner)
    assert merged.has_essential_manual_only is False
    assert merged.pending_coverage == ("SLA externo fuera de CI.",)

    ningun_doc = parse_criteria_markdown(
        """
        - [CA-1] Flujo OK | vehículo: existing-test | esencial: sí

        ## 4. Registro de Cobertura Pendiente
        - Ningún criterio manual-only queda sin cobertura en esta entrega.
        """,
        source_stage="spec",
    )
    assert ningun_doc.pending_coverage == ()
