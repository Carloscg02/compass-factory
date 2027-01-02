"""Spec 94 tests for contractual visual evidence (Part B)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from compass_factory.core.contract import (
    VERSION,
    ContractFormatError,
    TaskContract,
    effective_contract,
    find_errors,
    find_gaps,
    load_contract,
    parse_planned_criteria,
    parse_terms,
    protect_criteria,
    serialize_contract,
)
from compass_factory.core.criteria import (
    format_criteria_prompt_context,
    format_discovery_invariants_context,
    parse_criteria_markdown,
)
from compass_factory.core.models import (
    AcceptanceCriterion,
    CheckEvidenceItem,
    CriteriaContract,
    TaskStatus,
    VerificationVehicleKind,
)
from compass_factory.core.verification import (
    build_verification_evidence,
    deserialize_verification_evidence,
    format_evidence_compact_summary,
    format_pr_evidence_markdown,
    serialize_verification_evidence,
)

SLUG64 = "a" + "b" * 63
SLUG65 = "a" + "b" * 64


def _planned_visual(target: str, *, essential: str = "sí") -> str:
    return (
        "### Criteria Verification Contract\n"
        "```yaml\n"
        "contrato:\n"
        "  criterios:\n"
        "    - texto: \"Vista contractual.\"\n"
        "      prueba: visual-check\n"
        f"      objetivo: \"{target}\"\n"
        f"      esencial: {essential}\n"
        "```\n"
    )


def _terms_visual(target: str, *, essential: str = "sí"):
    return {
        "version": 2,
        "resultado": "resultado",
        "criterios": [
            {
                "id": "CA-1",
                "texto": "Vista contractual.",
                "prueba": "visual-check",
                "objetivo": target,
                "esencial": essential,
            }
        ],
        "alcance": {"permitir": ["web/"]},
    }


# T1 · CA-1, CA-2 ----------------------------------------------------------------


def test_v2_contract_stays_closed_and_rejects_extra_fields() -> None:
    assert VERSION == 2
    terms = parse_terms(_terms_visual("capture:visible"))
    assert terms.criteria[0].target == "capture:visible"
    with pytest.raises(ContractFormatError):
        parse_terms({**_terms_visual("capture:visible"), "extra": "x"})
    raw = json.loads(serialize_contract(
        TaskContract(source="brief", key="k", title="t", terms=terms, max_calls=1, order="o")
    ))
    assert raw["version"] == 2
    loaded = load_contract(json.dumps(raw))
    assert loaded is not None and loaded.terms.criteria[0].target == "capture:visible"


@pytest.mark.parametrize(
    "target",
    [
        "capture:a",
        f"capture:{SLUG64}",
        "capture:a,capture:b",
        "capture:slug-1,capture:slug-2",
    ],
)
def test_valid_visual_capture_objectives_are_literal_and_issue_free(target: str) -> None:
    planned = parse_planned_criteria(_planned_visual(target), source_stage="spec")
    assert planned.validation_issues == ()
    assert planned.criteria[0].target == target
    assert planned.criteria[0].vehicle_kind is VerificationVehicleKind.VISUAL_CHECK

    terms = parse_terms(_terms_visual(target))
    assert terms.criteria[0].target == target
    assert find_errors(terms) == ()
    contract = effective_contract(
        serialize_contract(
            TaskContract(
                source="brief",
                key="k",
                title="t",
                terms=terms,
                max_calls=1,
                order="o",
            )
        )
    )
    assert contract is not None
    assert contract.criteria[0].target == target


@pytest.mark.parametrize(
    "target",
    [
        "",
        "una vista legible en móvil",
        "[capture:recibo-movil]",
        "npm --prefix web run test:e2e",
        "web/tests/e2e/evidence.spec.ts",
        "web/tests/e2e/evidence.spec.ts::Captura",
    ],
)
def test_historical_or_free_visual_objectives_keep_compatibility(target: str) -> None:
    planned = parse_planned_criteria(_planned_visual(target), source_stage="spec")
    assert planned.validation_issues == ()
    assert planned.criteria[0].target == target
    terms = parse_terms(_terms_visual(target))
    assert find_errors(terms) == ()


@pytest.mark.parametrize(
    "target",
    [
        "capture:",
        "capture:../x",
        "capture:Mayus",
        "capture:-inicio",
        "capture:con_subrayado",
        f"capture:{SLUG65}",
        "capture:ok,capture:../x",
        "capture:ok,capture:bad_slug",
        "capture:a,capture:b,capture:c",
    ],
)
def test_malformed_visual_objective_records_criterion_issue_in_contract_and_plan(
    target: str,
) -> None:
    planned = parse_planned_criteria(_planned_visual(target), source_stage="spec")
    assert len(planned.criteria) == 1
    assert planned.criteria[0].essential is True
    assert planned.criteria[0].target == target
    matching = [issue for issue in planned.validation_issues if issue.startswith("CA-1:")]
    assert len(matching) == 1
    assert "objetivo visual" in matching[0].lower()

    terms = parse_terms(_terms_visual(target))
    errors = find_errors(terms)
    assert any("CA-1" in error and "objetivo visual" in error.lower() for error in errors)
    assert set(errors) <= set(find_gaps(terms))

    md = parse_criteria_markdown(
        f"- [CA-1] Vista contractual | vehículo: visual-check ({target}) | esencial: sí",
        source_stage="spec",
    )
    assert [issue for issue in md.validation_issues if issue.startswith("CA-1:")]


# T2 · CA-3 ---------------------------------------------------------------------


def _frozen_visual(target: str, *, essential: str = "sí"):
    terms = parse_terms(_terms_visual(target, essential=essential))
    return effective_contract(
        serialize_contract(
            TaskContract(
                source="brief",
                key="k",
                title="t",
                terms=terms,
                max_calls=1,
                order="o",
            )
        )
    )


def _plan_visual(target: str, *, essential: str = "sí") -> CriteriaContract:
    return parse_planned_criteria(_planned_visual(target, essential=essential), source_stage="plan")


@pytest.mark.parametrize(
    ("planned", "expected_vehicle"),
    [
        (CriteriaContract(), VerificationVehicleKind.VISUAL_CHECK),
        (
            parse_criteria_markdown(
                "- [CA-1] Vista | vehículo: manual-only | esencial: sí", source_stage="plan"
            ),
            VerificationVehicleKind.VISUAL_CHECK,
        ),
        (
            _plan_visual("capture:uno"),
            VerificationVehicleKind.VISUAL_CHECK,
        ),
        (
            _plan_visual(""),
            VerificationVehicleKind.VISUAL_CHECK,
        ),
        (
            parse_criteria_markdown(
                "- [CA-1] Vista | vehículo: new-seam-test (tests/test_x.py::test_x) | esencial: sí",
                source_stage="plan",
            ),
            VerificationVehicleKind.VISUAL_CHECK,
        ),
    ],
)
def test_protect_criteria_restores_visual_commitment_and_records_issue(
    planned: CriteriaContract, expected_vehicle: VerificationVehicleKind
) -> None:
    agreed = _frozen_visual("capture:uno,capture:dos")
    kept, restored = protect_criteria(agreed, planned)
    assert restored == ("CA-1",)
    assert len(kept.criteria) == 1
    criterion = kept.criteria[0]
    assert criterion.id == "CA-1"
    assert criterion.vehicle_kind is expected_vehicle
    assert criterion.target == "capture:uno,capture:dos"
    assert criterion.essential is True
    assert any(issue.startswith("CA-1:") for issue in kept.validation_issues)


def test_protect_criteria_accepts_plan_concretizing_visual_without_views() -> None:
    agreed = _frozen_visual("")
    planned = _plan_visual("capture:nueva")
    kept, restored = protect_criteria(agreed, planned)
    assert restored == ()
    assert kept.criteria[0].target == "capture:nueva"
    assert kept.criteria[0].criterion == "Vista contractual."
    assert kept.criteria[0].essential is True
    assert kept.validation_issues == ()


def test_protect_criteria_auto_id_visual_match_reports_no_restore_issue() -> None:
    agreed = _frozen_visual("capture:uno")
    planned = _plan_visual("capture:uno")
    assert planned.criteria[0].auto_id is True
    kept, _restored = protect_criteria(agreed, planned)
    assert kept.validation_issues == ()
    assert kept.criteria[0].id == "CA-1"
    assert kept.criteria[0].vehicle_kind is VerificationVehicleKind.VISUAL_CHECK


def test_discovery_invariants_and_builder_guidance_explain_canonical_visual_target() -> None:
    from compass_factory.core.discovery import build_discovery_prompt

    discovery_context = format_discovery_invariants_context(())
    assert "capture:<slug>" in discovery_context
    assert "captureMobileEvidence" in discovery_context
    assert "[capture:" in discovery_context
    assert "sintétic" in discovery_context.lower()

    prompt = build_discovery_prompt(
        repo_path=Path("."), initial_idea="Vista", turns=(), user_message="Vista"
    )
    assert "capture:<slug>" in prompt
    assert "captureMobileEvidence" in prompt
    assert "Leave `objetivo` empty" not in prompt

    contract = parse_criteria_markdown(
        "- [CA-1] Vista | vehículo: visual-check (capture:vista) | esencial: sí",
        source_stage="plan",
    )
    builder = format_criteria_prompt_context(contract, stage_role="builder")
    assert "capture:<slug>" in builder
    assert "captureMobileEvidence" in builder
    assert "[capture:" in builder


# T3 · CA-2, CA-4 -----------------------------------------------------------------


def _capture_worker_fixture(
    tmp_path: Path,
    *,
    title: str,
    context_brief: str | None = None,
    steps: tuple[tuple[str, str, str], ...] = (),
):
    import subprocess

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.core.models import (
        ArtifactsConfig,
        FactoryConfig,
        PipelineStageConfig,
        RiskPolicyConfig,
        StageKind,
        StepRunInput,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry
    from compass_factory.core.worker import FactoryWorker

    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@e.invalid"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / ".gitignore").write_text("labels.txt\n", encoding="utf-8")
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "trees",
        brain_path=None,
        commands=VerificationCommands(
            e2e_cmd='printf %s "$COMPASS_EVIDENCE_LABELS" > labels.txt'
        ),
        stages=(
            PipelineStageConfig("verify", StageKind.COMMAND, commands=("e2e_cmd",)),
            PipelineStageConfig("risk_gate", StageKind.GATE),
        ),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False),
        artifacts=ArtifactsConfig(root_dir=tmp_path / "artifacts"),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=SubprocessChecker(),
        artifact_store=LocalArtifactStore(cfg.artifacts),
    )
    task = orch.enqueue_task(
        repo, title, cfg, task_id="task-capture-env", context_brief=context_brief
    )
    for stage_id, role, summary in steps:
        store.record_step_run(
            task.task_id,
            StepRunInput(
                stage_id=stage_id,
                role=role,
                runner="opencode",
                status="failure" if "failed" in summary else "success",
                summary=summary,
            ),
        )
    worker = FactoryWorker(store, orch, lambda _repo: cfg)
    finished = worker.run_once()
    assert finished is not None
    assert finished.worktree_path is not None
    labels = (Path(finished.worktree_path) / "labels.txt").read_text(encoding="utf-8")
    return labels


def test_command_stage_exports_contractual_then_title_then_latest_successful_builder(
    tmp_path: Path,
) -> None:
    brief = (
        "Algo\n```contrato\n"
        "version: 2\n"
        "resultado: Vista contractual\n"
        "criterios:\n"
        "  - id: CA-1\n"
        "    texto: Vista contractual.\n"
        "    prueba: visual-check\n"
        "    objetivo: capture:contract-a,capture:contract-b\n"
        "    esencial: sí\n"
        "alcance:\n"
        "  permitir: [app.py]\n"
        "```\n"
    )
    labels = _capture_worker_fixture(
        tmp_path,
        title="[capture:title-c] [capture:contract-a]",
        context_brief=brief,
        steps=(
            ("build", "builder", "[capture:old-c]"),
            ("build", "builder", "[capture:build-c] [capture:title-c]"),
            ("build", "builder", "failed [capture:failed-d]"),
        ),
    )
    assert labels == "contract-a,contract-b"


def test_command_stage_exports_at_most_two_valid_title_and_builder_labels(
    tmp_path: Path,
) -> None:
    labels = _capture_worker_fixture(
        tmp_path,
        title="[capture:title-a] [capture:../x] [capture:Bad] [capture:title-b] [capture:title-c]",
        steps=(
            ("build", "builder", "[capture:older-c]"),
            ("build", "builder", "[capture:build-a] [capture:title-b]"),
            ("build", "builder", "failed [capture:failed-d]"),
        ),
    )
    assert labels == "title-a,title-b"


def test_command_stage_discards_malformed_visual_declaration_and_uses_builder_fallback(
    tmp_path: Path,
) -> None:
    brief = (
        "Algo\n```contrato\n"
        "version: 2\n"
        "resultado: Vista contractual\n"
        "criterios:\n"
        "  - id: CA-1\n"
        "    texto: Vista contractual.\n"
        "    prueba: visual-check\n"
        "    objetivo: capture:bad_slug\n"
        "    esencial: sí\n"
        "alcance:\n"
        "  permitir: [app.py]\n"
        "```\n"
    )
    labels = _capture_worker_fixture(
        tmp_path,
        title="[capture:UpperCase] sin etiquetas válidas",
        context_brief=brief,
        steps=(
            ("build", "builder", "[capture:build-a] [capture:build-b]"),
        ),
    )
    assert labels == "build-a,build-b"


def test_summary_cleanup_uses_strict_capture_grammar_and_keeps_invalid_tags() -> None:
    from compass_factory.core.verification import _sanitize_change_summary

    valid64 = "a" + "b" * 63
    invalid65 = "a" + "b" * 64
    cleaned = _sanitize_change_summary(
        "Hecho [capture:ok] [capture:ok-dos] [capture:../x] [capture:Mayus] "
        f"[capture:bad_slug] [capture:] [capture:{valid64}] [capture:{invalid65}]"
    )
    assert "[capture:ok]" not in cleaned
    assert "[capture:ok-dos]" not in cleaned
    assert f"[capture:{valid64}]" not in cleaned
    for kept in (
        "[capture:../x]",
        "[capture:Mayus]",
        "[capture:bad_slug]",
        "[capture:]",
        f"[capture:{invalid65}]",
    ):
        assert kept in cleaned


# T4 · CA-5, CA-6, CA-14 ----------------------------------------------------------


def _run_receipt_fixture(
    tmp_path: Path,
    *,
    e2e_cmd: str,
    title: str,
    steps: tuple[tuple[str, str, str, str], ...] = (),
    auto_prune: bool = False,
    context_brief: str | None = None,
):
    import subprocess

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.subprocess_checker import SubprocessChecker
    from compass_factory.core.models import (
        ArtifactsConfig,
        FactoryConfig,
        PipelineStageConfig,
        RiskPolicyConfig,
        StageKind,
        StepRunInput,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry
    from compass_factory.core.worker import FactoryWorker

    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@e.invalid"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "trees",
        brain_path=None,
        commands=VerificationCommands(e2e_cmd=e2e_cmd),
        stages=(
            PipelineStageConfig("verify", StageKind.COMMAND, commands=("e2e_cmd",)),
            PipelineStageConfig("risk_gate", StageKind.GATE),
        ),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False),
        artifacts=ArtifactsConfig(
            root_dir=tmp_path / "artifacts", auto_prune_on_complete=auto_prune
        ),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=SubprocessChecker(),
        artifact_store=LocalArtifactStore(cfg.artifacts),
    )
    task = orch.enqueue_task(
        repo, title, cfg, task_id="task-receipt", context_brief=context_brief
    )
    for stage_id, role, status, summary in steps:
        store.record_step_run(
            task.task_id,
            StepRunInput(
                stage_id=stage_id, role=role, runner="opencode", status=status, summary=summary
            ),
        )
    finished = FactoryWorker(store, orch, lambda _repo: cfg).run_once()
    assert finished is not None
    receipt = deserialize_verification_evidence(finished.verification_evidence_json)
    assert receipt is not None
    return finished, receipt


def test_receipt_captured_and_missing_labels_roundtrip_and_legacy_default() -> None:
    payload = {
        "stage_id": "verify",
        "checks": [],
        "all_checks_passed": False,
        "captured_labels": ["primera", "segunda"],
        "missing_captures": ["tercera"],
    }
    restored = deserialize_verification_evidence(json.dumps(payload))
    assert restored is not None
    assert restored.captured_labels == ("primera", "segunda")
    assert restored.missing_captures == ("tercera",)
    assert not set(restored.captured_labels) & set(restored.missing_captures)
    assert len(restored.captured_labels) == len(set(restored.captured_labels))

    legacy = {
        "stage_id": "check",
        "checks": [{"command": "pytest", "passed": True, "exit_code": 0, "duration_sec": 1.0}],
        "all_checks_passed": True,
        "missing_captures": ["filtro-movil"],
        "recorded_at": "2026-12-11T08:00:00Z",
    }
    historical = deserialize_verification_evidence(json.dumps(legacy))
    assert historical is not None
    assert historical.captured_labels == ()
    assert historical.missing_captures == ("filtro-movil",)
    assert historical.candidate_digest is None


def _png_script(*files: str, fail: bool = False, bad_sidecar: bool = False) -> str:
    parts = []
    for name in files:
        parts.append(
            f"printf PNG > \"$COMPASS_ARTIFACTS_DIR\"/{name}; "
            + (
                f"printf not-a-digest > \"$COMPASS_ARTIFACTS_DIR\"/{name}.sha256"
                if bad_sidecar
                else f"printf %064d 1 > \"$COMPASS_ARTIFACTS_DIR\"/{name}.sha256"
            )
        )
    if fail:
        parts.append("exit 1")
    return " && ".join(parts) if parts else "true"


def test_failed_command_leaves_every_requested_view_missing_even_with_valid_png(
    tmp_path: Path,
) -> None:
    _task, receipt = _run_receipt_fixture(
        tmp_path,
        e2e_cmd=_png_script("one.png", fail=True),
        title="Vista [capture:one]",
    )
    assert receipt.captured_labels == ()
    assert receipt.missing_captures == ("one",)
    assert all(artifact.diagnostic for artifact in receipt.artifacts)
    assert {artifact.path for artifact in receipt.artifacts} == {"one.png"}


def test_successful_command_partitions_captured_and_missing_and_ignores_foreign_or_video(
    tmp_path: Path,
) -> None:
    cmd = (
        f"{_png_script('one.png', 'extra.png')} && "
        'printf VID > "$COMPASS_ARTIFACTS_DIR"/clip.webm && '
        'printf %064d 2 > "$COMPASS_ARTIFACTS_DIR"/clip.webm.sha256'
    )
    _task, receipt = _run_receipt_fixture(
        tmp_path,
        e2e_cmd=cmd,
        title="Vistas [capture:one] [capture:clip] [capture:extra]",
    )
    # Global selection keeps the first two requested labels: one, clip.
    assert receipt.captured_labels == ("one",)
    assert receipt.missing_captures == ("clip",)
    by_path = {artifact.path: artifact for artifact in receipt.artifacts}
    assert by_path["one.png"].diagnostic is False
    assert by_path["extra.png"].diagnostic is True
    assert by_path["clip.webm"].diagnostic is True


def test_successful_command_without_media_keeps_empty_captured_and_all_missing(
    tmp_path: Path,
) -> None:
    _task, receipt = _run_receipt_fixture(
        tmp_path,
        e2e_cmd="true",
        title="Vistas [capture:uno] [capture:dos]",
    )
    assert receipt.captured_labels == ()
    assert receipt.missing_captures == ("uno", "dos")
    assert receipt.artifacts == ()


def test_invalid_build_digest_does_not_accredit_a_selected_png(tmp_path: Path) -> None:
    _task, receipt = _run_receipt_fixture(
        tmp_path,
        e2e_cmd=_png_script("one.png", bad_sidecar=True),
        title="Vista [capture:one]",
    )
    assert receipt.captured_labels == ()
    assert receipt.missing_captures == ("one",)
    assert all(artifact.diagnostic for artifact in receipt.artifacts)


# T5 · CA-6, CA-7 -----------------------------------------------------------------

DIGEST = "ab" * 32
BUILD_DIGEST = "cd" * 32


def _visual_criterion(
    criterion_id: str = "CA-1",
    target: str = "capture:uno,capture:dos",
    *,
    essential: bool = True,
) -> AcceptanceCriterion:
    return AcceptanceCriterion(
        id=criterion_id,
        criterion=f"Vista {criterion_id}.",
        vehicle_kind=VerificationVehicleKind.VISUAL_CHECK,
        vehicle_raw="visual-check",
        target=target,
        essential=essential,
        target_literal=True,
    )


def _visual_evidence(
    *criteria: AcceptanceCriterion,
    captured_labels: tuple[str, ...] = (),
    missing_captures: tuple[str, ...] = (),
    artifacts=(),
    all_checks_passed: bool = True,
    candidate_digest: str | None = DIGEST,
    attempt: int | None = 1,
    evidence_stale: bool = False,
    stale_by_sync: bool = False,
    stage_id: str = "verify",
    criterion_tests=None,
):
    evidence = build_verification_evidence(
        stage_id=stage_id,
        checks=(
            CheckEvidenceItem("npm --prefix web run test:e2e", all_checks_passed, 0, 1.0),
        ),
        criteria=CriteriaContract(criteria=criteria),
        criterion_tests=criterion_tests,
    )
    return replace(
        evidence,
        all_checks_passed=all_checks_passed,
        candidate_digest=candidate_digest,
        attempt=attempt,
        evidence_stale=evidence_stale,
        stale_by_sync=stale_by_sync,
        captured_labels=captured_labels,
        missing_captures=missing_captures,
        artifacts=tuple(artifacts),
    )


def _artifact(
    path: str,
    *,
    kind: str = "screenshot",
    build_digest: str | None = BUILD_DIGEST,
    diagnostic: bool = False,
    stage_id: str = "verify",
    attempt: int = 1,
):
    from compass_factory.core.models import EvidenceArtifact

    return EvidenceArtifact(
        path=path,
        kind=kind,
        build_digest=build_digest,
        diagnostic=diagnostic,
        stage_id=stage_id,
        attempt=attempt,
    )


def test_visual_projection_table_states_and_details() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    free = project_criterion_evidence(_visual_evidence(_visual_criterion(target=""))).items[0]
    assert (free.state, free.linked, free.detail) == ("pending", False, "Sin vínculo exigible")
    historical = project_criterion_evidence(
        _visual_evidence(_visual_criterion(target="[capture:uno]"))
    ).items[0]
    assert (historical.state, historical.linked) == ("pending", False)
    malformed = project_criterion_evidence(
        _visual_evidence(_visual_criterion(target="capture:bad_slug"))
    ).items[0]
    assert (malformed.state, malformed.linked) == ("pending", False)

    contract = (_visual_criterion(),)
    for evidence in (
        _visual_evidence(*contract, evidence_stale=True, captured_labels=("uno", "dos")),
        _visual_evidence(*contract, stale_by_sync=True, captured_labels=("uno", "dos")),
        _visual_evidence(*contract, attempt=0, captured_labels=("uno", "dos")),
        _visual_evidence(*contract, attempt=None, captured_labels=("uno", "dos")),
        _visual_evidence(*contract, candidate_digest=None, captured_labels=("uno", "dos")),
        _visual_evidence(
            *contract, candidate_digest="not-a-digest", captured_labels=("uno", "dos")
        ),
    ):
        item = project_criterion_evidence(evidence).items[0]
        assert (item.state, item.linked) == ("expired", False)
        assert item.detail

    captured = project_criterion_evidence(
        _visual_evidence(*contract, captured_labels=("dos", "uno"))
    ).items[0]
    assert (captured.state, captured.linked) == ("captured", True)
    assert captured.state != "pass"

    partial = project_criterion_evidence(
        _visual_evidence(
            *contract,
            captured_labels=("dos",),
            missing_captures=("uno",),
        )
    ).items[0]
    assert (partial.state, partial.linked) == ("absent", False)
    assert "uno" in partial.detail and "dos" not in partial.detail

    partial2 = project_criterion_evidence(
        _visual_evidence(
            *contract,
            captured_labels=("uno",),
            missing_captures=("dos",),
        )
    ).items[0]
    assert partial2.state == "absent" and "dos" in partial2.detail
    assert "uno" not in partial2.detail


def test_visual_projection_fallback_for_legacy_artifacts_and_missing_partial() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    contract = (_visual_criterion(),)
    legacy_captured = _visual_evidence(
        *contract,
        artifacts=(
            _artifact("uno.png"),
            _artifact("dos.png"),
        ),
    )
    item = project_criterion_evidence(legacy_captured).items[0]
    assert (item.state, item.linked) == ("captured", True)

    for bad_artifacts in (
        (_artifact("uno.png", diagnostic=True), _artifact("dos.png")),
        (_artifact("uno.png", build_digest=None), _artifact("dos.png")),
        (_artifact("uno.png", build_digest="bad"), _artifact("dos.png")),
        (_artifact("uno.png", stage_id="check"), _artifact("dos.png")),
        (_artifact("uno.png", attempt=2), _artifact("dos.png")),
        (_artifact("uno.png", kind="video"), _artifact("dos.png")),
        (_artifact("other.png"), _artifact("dos.png")),
    ):
        item = project_criterion_evidence(
            _visual_evidence(*contract, all_checks_passed=True, artifacts=bad_artifacts)
        ).items[0]
        assert item.state == "absent" and item.linked is False
        assert "uno" in item.detail

    red = project_criterion_evidence(
        _visual_evidence(
            *contract,
            all_checks_passed=False,
            missing_captures=("uno", "dos"),
            artifacts=(_artifact("uno.png"), _artifact("dos.png")),
        )
    ).items[0]
    assert red.state == "absent" and red.linked is False
    assert "uno" in red.detail and "dos" in red.detail


def test_failed_checks_never_accredit_captured_labels() -> None:
    from compass_factory.core.criterion_evidence import (
        accredited_visual_labels,
        project_criterion_evidence,
    )

    evidence = replace(
        _visual_evidence(
            _visual_criterion("CA-1", "capture:uno"),
            captured_labels=("uno",),
        ),
        checks=(CheckEvidenceItem("e2e", False, 1, 1.0),),
        all_checks_passed=False,
    )
    assert accredited_visual_labels(evidence) == ()
    item = project_criterion_evidence(evidence).items[0]
    assert (item.state, item.linked) == ("absent", False)
    assert "uno" in item.detail


def test_visual_projection_handles_third_view_outside_global_cap_and_duplicates() -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    contract = (
        _visual_criterion("CA-1", "capture:uno,capture:dos"),
        _visual_criterion("CA-2", "capture:tres"),
    )
    projection = project_criterion_evidence(
        _visual_evidence(*contract, captured_labels=("uno", "dos"))
    )
    assert [item.state for item in projection.items] == ["captured", "absent"]
    assert "tres" in projection.items[1].detail
    assert "uno" not in projection.items[1].detail

    duplicate = project_criterion_evidence(
        _visual_evidence(
            _visual_criterion("CA-1", "capture:uno"),
            _visual_criterion("CA-1", "capture:uno"),
            captured_labels=("uno",),
        )
    )
    assert [item.state for item in duplicate.items] == ["duplicate", "duplicate"]
    assert all(item.linked is False for item in duplicate.items)


def test_visual_markdown_and_compact_do_not_count_capture_as_passed() -> None:
    contract = (
        _visual_criterion("CA-1", "capture:uno"),
        _visual_criterion("CA-2", "capture:dos"),
    )
    evidence = _visual_evidence(
        *contract,
        captured_labels=("uno",),
        missing_captures=("dos",),
    )
    markdown = format_pr_evidence_markdown(evidence)
    assert "CAPTURA ACREDITADA" in markdown
    assert "revisión visual pendiente" in markdown
    assert "AUSENTE" in markdown
    assert "dos" in markdown
    compact = format_evidence_compact_summary(evidence)
    assert "CA-1" in compact and "capturada" in compact.lower()
    assert "CA-2" in compact and "ausencia" in compact.lower()
    assert "vinculado:PASS" not in compact


def test_http_criterion_detail_orders_captured_before_pass_and_links_only_valid_digest() -> None:
    from compass_factory.adapters.web_api import _criterion_detail
    from compass_factory.core.models import CriterionTest

    pass_criterion = AcceptanceCriterion(
        id="CA-1",
        criterion="Prueba superada",
        vehicle_kind=VerificationVehicleKind.NEW_SEAM_TEST,
        vehicle_raw="new-seam-test",
        target="tests/test_x.py::test_x",
        essential=True,
    )
    captured = _visual_criterion("CA-2", "capture:uno")
    absent = _visual_criterion("CA-3", "capture:dos")
    evidence = _visual_evidence(
        pass_criterion,
        captured,
        absent,
        captured_labels=("uno",),
        missing_captures=("dos",),
        criterion_tests=(CriterionTest("tests/test_x.py::test_x", "pass"),),
    )
    detail = _criterion_detail(evidence, False)
    assert detail is not None
    rows = detail["items"]
    assert [row["state"] for row in rows] == ["captured", "absent", "pass"]
    by_id = {row["criterion_id"]: row for row in rows}
    assert by_id["CA-1"]["checked_digest"] == DIGEST
    assert by_id["CA-2"]["checked_digest"] == DIGEST
    assert by_id["CA-3"]["checked_digest"] is None

    expired = _criterion_detail(
        _visual_evidence(captured, captured_labels=("uno",), evidence_stale=True), True
    )
    assert expired is not None
    assert expired["items"][0]["state"] == "expired"
    assert expired["items"][0]["checked_digest"] is None


# T6 · CA-8 -----------------------------------------------------------------------


def test_auto_merge_veto_reason_includes_essential_visual_and_respects_previous() -> None:
    visual = CriteriaContract(criteria=(_visual_criterion(target=""),))
    assert visual.auto_merge_veto_reason == "criteria:essential-visual-check"
    optional = CriteriaContract(
        criteria=(_visual_criterion(target="capture:uno", essential=False),)
    )
    assert optional.auto_merge_veto_reason is None
    manual = AcceptanceCriterion(
        id="CA-1",
        criterion="Manual",
        vehicle_kind=VerificationVehicleKind.MANUAL_ONLY,
        vehicle_raw="manual-only",
        essential=True,
    )
    assert (
        CriteriaContract(criteria=(manual, _visual_criterion("CA-2", "capture:uno")))
        .auto_merge_veto_reason
        == "criteria:essential-manual-only"
    )
    issues = CriteriaContract(
        criteria=(_visual_criterion(target="capture:uno"),),
        validation_issues=("CA-1: aviso",),
    )
    assert issues.auto_merge_veto_reason == "criteria:validation-issues"


@pytest.mark.parametrize("target", ["capture:uno", ""])
def test_risk_gate_always_requires_human_approval_for_essential_visual(
    target: str,
) -> None:
    from compass_factory.core.models import RiskLevel, RiskPolicyConfig
    from compass_factory.core.risk_gate import evaluate_risk

    contract = CriteriaContract(criteria=(_visual_criterion(target=target),))
    evaluation = evaluate_risk(
        changed_files=["web/src/app.tsx"],
        added_lines=5,
        deleted_lines=1,
        policy=RiskPolicyConfig(auto_merge_low_risk=True),
        criteria=contract,
        missing_captures=(),
    )
    assert evaluation.level is RiskLevel.LOW_RISK
    assert evaluation.requires_human_approval is True
    assert evaluation.auto_merge_allowed is False
    assert evaluation.triggered_rules.count("criteria:essential-visual-check") == 1
    assert "evidence:missing-capture" not in evaluation.triggered_rules


def test_risk_gate_optional_title_only_request_does_not_trigger_visual_rules() -> None:
    from compass_factory.core.models import RiskPolicyConfig
    from compass_factory.core.risk_gate import evaluate_risk

    optional = CriteriaContract(
        criteria=(_visual_criterion(target="capture:uno", essential=False),)
    )
    evaluation = evaluate_risk(
        changed_files=["web/src/app.tsx"],
        added_lines=1,
        deleted_lines=0,
        policy=RiskPolicyConfig(auto_merge_low_risk=True),
        criteria=optional,
        missing_captures=("uno",),
    )
    assert evaluation.auto_merge_allowed is True
    assert evaluation.requires_human_approval is False
    assert evaluation.triggered_rules == ()

    title_only = evaluate_risk(
        changed_files=["web/src/app.tsx"],
        added_lines=1,
        deleted_lines=0,
        policy=RiskPolicyConfig(auto_merge_low_risk=True),
        criteria=CriteriaContract(),
        missing_captures=("uno",),
    )
    assert title_only.auto_merge_allowed is True
    assert title_only.triggered_rules == ()


def test_risk_gate_adds_missing_capture_only_for_essential_contractual_view_and_green_evidence(
) -> None:
    from compass_factory.core.models import RiskPolicyConfig
    from compass_factory.core.risk_gate import evaluate_risk

    contract = CriteriaContract(
        criteria=(
            _visual_criterion("CA-1", "capture:uno,capture:dos"),
            _visual_criterion("CA-2", "capture:tres", essential=False),
        )
    )
    policy = RiskPolicyConfig(auto_merge_low_risk=True)

    def risk(evidence_gap: str | None, missing: tuple[str, ...]):
        return evaluate_risk(
            changed_files=["web/src/app.tsx"],
            added_lines=1,
            deleted_lines=0,
            policy=policy,
            criteria=contract,
            evidence_gap=evidence_gap,
            missing_captures=missing,
        )

    missing = risk(None, ("dos",))
    assert "evidence:missing-capture" in missing.triggered_rules
    assert missing.triggered_rules.count("evidence:missing-capture") == 1
    assert missing.requires_human_approval is True and missing.auto_merge_allowed is False

    unrelated = risk(None, ("tres", "titulo"))
    assert "evidence:missing-capture" not in unrelated.triggered_rules

    stale_or_failed = risk("evidence:stale", ("dos",))
    assert "evidence:missing-capture" not in stale_or_failed.triggered_rules
    assert "evidence:stale" in stale_or_failed.triggered_rules

    high = evaluate_risk(
        changed_files=["deploy/nginx.conf"],
        added_lines=1,
        deleted_lines=0,
        policy=RiskPolicyConfig(auto_merge_low_risk=True, protected_paths=("deploy/",)),
        criteria=contract,
        missing_captures=("dos",),
    )
    assert high.level.value == "high_risk"
    assert "criteria:essential-visual-check" in high.triggered_rules
    assert "evidence:missing-capture" in high.triggered_rules


def test_visual_risk_rules_are_explained_in_summary_and_pr_with_concrete_views() -> None:
    from compass_factory.core.verification import explain_risk_rule

    visual = explain_risk_rule("criteria:essential-visual-check")
    assert visual.code == "criteria:essential-visual-check"
    assert "visual" in visual.explanation.lower()
    missing = explain_risk_rule("evidence:missing-capture")
    assert missing.code == "evidence:missing-capture"
    assert "captura" in missing.explanation.lower()

    contract = CriteriaContract(
        criteria=(_visual_criterion("CA-1", "capture:uno,capture:dos"),)
    )
    evidence = _visual_evidence(
        *contract.criteria,
        captured_labels=("uno",),
        missing_captures=("dos",),
    )
    evidence = replace(
        evidence,
        triggered_risk_rules=(
            "criteria:essential-visual-check",
            "evidence:missing-capture",
        ),
    )
    pr = format_pr_evidence_markdown(evidence)
    assert "criteria:essential-visual-check" in pr
    assert "evidence:missing-capture" in pr
    assert visual.explanation in pr
    assert missing.explanation in pr
    assert "dos" in pr
    assert "revisión visual" in pr.lower()


def test_ready_receipt_missing_visual_helper_requires_current_green_receipt() -> None:
    from compass_factory.core.criterion_evidence import missing_visual_slugs_for_ready_receipt

    contract = CriteriaContract(criteria=(_visual_criterion("CA-1", "capture:uno,capture:dos"),))
    ready = _visual_evidence(
        *contract.criteria, captured_labels=("uno",), missing_captures=("dos",)
    )
    assert missing_visual_slugs_for_ready_receipt(ready, contract) == ("dos",)
    assert (
        missing_visual_slugs_for_ready_receipt(
            replace(ready, all_checks_passed=False), contract
        )
        == ()
    )
    assert (
        missing_visual_slugs_for_ready_receipt(replace(ready, evidence_stale=True), contract)
        == ()
    )
    assert (
        missing_visual_slugs_for_ready_receipt(
            replace(ready, candidate_digest="bad"), contract
        )
        == ()
    )
    assert missing_visual_slugs_for_ready_receipt(None, contract) == ()


# T7 · CA-9 -----------------------------------------------------------------------


def _cancel_fixture(tmp_path: Path, *, auto_prune: bool):
    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.adapters.workflow_loader import FileWorkflowLoader
    from compass_factory.core.models import (
        ArtifactsConfig,
        FactoryConfig,
        RiskPolicyConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry

    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "trees",
        brain_path=None,
        commands=VerificationCommands(),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False),
        artifacts=ArtifactsConfig(
            root_dir=tmp_path / "artifacts", auto_prune_on_complete=auto_prune
        ),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    art_store = LocalArtifactStore(cfg.artifacts)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=object(),
        artifact_store=art_store,
        workflow_loader=FileWorkflowLoader(),
    )
    task = store.create_task("task-cancel", str(tmp_path), "Cancelar vista")
    store.transition_task(task.task_id, TaskStatus.RUNNING, current_stage="verify")
    staging = art_store.prepare_staging_dir(task.task_id)
    (staging / "uno.png").write_bytes(b"PNG")
    (staging / "uno.png.sha256").write_text("0" * 63 + "1", encoding="utf-8")
    media = art_store.collect_media_artifacts(task.task_id, [staging])
    art_store.cleanup_staging_dir(task.task_id)
    diff = art_store.save_diff_snapshot(task.task_id, "diff --git a/a.py b/a.py\n+1\n")
    assert diff is not None
    evidence = _visual_evidence(
        _visual_criterion("CA-1", "capture:uno"),
        captured_labels=("uno",),
        artifacts=(*media, diff),
    )
    store.save_verification_evidence(
        task.task_id, serialize_verification_evidence(evidence)
    )
    return cfg, store, art_store, orch, task.task_id


def test_cancel_with_auto_prune_removes_media_keeps_diff_labels_and_projection(
    tmp_path: Path,
) -> None:
    from compass_factory.core.criterion_evidence import project_criterion_evidence

    cfg, store, art_store, orch, task_id = _cancel_fixture(tmp_path, auto_prune=True)
    cancelled = orch.cancel_task(task_id, reason="Stop", config=cfg)
    assert cancelled.status == TaskStatus.CANCELLED
    assert [a.path for a in art_store.list_artifacts(task_id)] == ["diff.patch"]
    reloaded = store.get_task(task_id)
    assert reloaded is not None
    receipt = deserialize_verification_evidence(reloaded.verification_evidence_json)
    assert receipt is not None
    assert [a.path for a in receipt.artifacts] == ["diff.patch"]
    assert receipt.captured_labels == ("uno",)
    assert receipt.missing_captures == ()
    assert receipt.criteria is not None
    projection = project_criterion_evidence(receipt)
    assert projection is not None
    assert projection.items[0].state == "captured"
    assert projection.items[0].linked is True


def test_cancel_without_config_skips_prune_even_after_enqueue_and_respects_flag(
    tmp_path: Path,
) -> None:
    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.core.models import (
        ArtifactsConfig,
        FactoryConfig,
        PipelineStageConfig,
        StageKind,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry

    default_cfg, store, art_store, orch, task_id = _cancel_fixture(
        tmp_path / "default", auto_prune=False
    )
    cancelled = orch.cancel_task(task_id, reason="Stop", config=default_cfg)
    assert cancelled.status == TaskStatus.CANCELLED
    assert {a.path for a in art_store.list_artifacts(task_id)} == {"uno.png", "diff.patch"}

    class RecordingArtifacts:
        def __init__(self) -> None:
            self.delete_calls = 0

        def delete_media_artifacts(self, _task_id):
            self.delete_calls += 1
            return (0, 0)

        def list_artifacts(self, _task_id):
            return ()

    path = tmp_path / "no-config"
    path.mkdir(parents=True)
    cfg = FactoryConfig(
        db_path=path / "factory.db",
        worktree_base_dir=path / "trees",
        brain_path=None,
        commands=VerificationCommands(),
        stages=(PipelineStageConfig("verify", StageKind.COMMAND, commands=("test_cmd",)),),
        artifacts=ArtifactsConfig(
            root_dir=path / "artifacts", auto_prune_on_complete=True
        ),
    )
    store2 = SqliteTaskStore(cfg.db_path)
    store2.initialize()
    artifacts = RecordingArtifacts()
    orch2 = SddPipelineOrchestrator(
        store=store2,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=object(),
        artifact_store=artifacts,
    )
    task = orch2.enqueue_task(path, "Tarea sin config efectiva", cfg)
    assert not hasattr(orch2, "_task_configs")
    cancelled2 = orch2.cancel_task(task.task_id)
    assert cancelled2.status == TaskStatus.CANCELLED
    assert artifacts.delete_calls == 0


def test_cancel_prune_error_does_not_break_cancel_notification_cascade_or_result(
    tmp_path: Path, monkeypatch
) -> None:
    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.core.models import (
        ArtifactsConfig,
        FactoryConfig,
        NotificationEvent,
        RiskPolicyConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry

    class Notifier:
        def __init__(self) -> None:
            self.events: list[NotificationEvent] = []

        def notify(self, event: NotificationEvent) -> None:
            self.events.append(event)

    class BrokenStore:
        def __init__(self, *, delete_fails: bool = True) -> None:
            self.delete_calls = 0
            self.list_calls = 0
            self._delete_fails = delete_fails

        def delete_media_artifacts(self, _task_id):
            self.delete_calls += 1
            if self._delete_fails:
                raise OSError("disk read-only")
            return (1, 1)

        def list_artifacts(self, _task_id):
            self.list_calls += 1
            raise OSError("cannot list")

    path = tmp_path / "broken"
    path.mkdir(parents=True)
    cfg = FactoryConfig(
        db_path=path / "factory.db",
        worktree_base_dir=path / "trees",
        brain_path=None,
        commands=VerificationCommands(),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False),
        artifacts=ArtifactsConfig(
            root_dir=path / "artifacts", auto_prune_on_complete=True
        ),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    notifier = Notifier()
    broken = BrokenStore()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=object(),
        notifier=notifier,
        artifact_store=broken,
    )
    store.create_task("parent", str(path), "Parent")
    store.transition_task("parent", TaskStatus.RUNNING, current_stage="verify")
    store.create_task("child", str(path), "Child", depends_on_task_id="parent")
    cancelled = orch.cancel_task("parent", reason="Stop", config=cfg)
    assert cancelled.status == TaskStatus.CANCELLED
    assert broken.delete_calls == 1
    assert any(e.event_type == "task_cancelled" for e in notifier.events)
    child = store.get_task("child")
    assert child is not None and child.status == TaskStatus.FAILED

    # list_artifacts failure is also isolated after media deletion runs.
    path_list = tmp_path / "list-error"
    path_list.mkdir(parents=True)
    cfg_list = FactoryConfig(
        db_path=path_list / "factory.db",
        worktree_base_dir=path_list / "trees",
        brain_path=None,
        commands=VerificationCommands(),
        artifacts=ArtifactsConfig(
            root_dir=path_list / "artifacts", auto_prune_on_complete=True
        ),
    )
    store_list = SqliteTaskStore(cfg_list.db_path)
    store_list.initialize()
    notifier_list = Notifier()
    broken_list = BrokenStore(delete_fails=False)
    orch_list = SddPipelineOrchestrator(
        store=store_list,
        worktree_manager=GitWorktreeManager(cfg_list.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=object(),
        notifier=notifier_list,
        artifact_store=broken_list,
    )
    store_list.create_task("t-list", str(path_list), "List")
    store_list.transition_task("t-list", TaskStatus.RUNNING, current_stage="verify")
    store_list.create_task(
        "child-list", str(path_list), "Child list", depends_on_task_id="t-list"
    )
    store_list.save_verification_evidence(
        "t-list",
        serialize_verification_evidence(
            _visual_evidence(_visual_criterion("CA-1", "capture:uno"), captured_labels=("uno",))
        ),
    )
    cancelled_list = orch_list.cancel_task("t-list", reason="Stop", config=cfg_list)
    assert cancelled_list.status == TaskStatus.CANCELLED
    assert broken_list.delete_calls == 1
    assert broken_list.list_calls == 1
    assert any(e.event_type == "task_cancelled" for e in notifier_list.events)
    child_list = store_list.get_task("child-list")
    assert child_list is not None and child_list.status == TaskStatus.FAILED

    # Verification evidence persistence failure is isolated too.
    class RecordingArtifacts:
        def __init__(self) -> None:
            self.delete_calls = 0
            self.list_calls = 0

        def delete_media_artifacts(self, _task_id):
            self.delete_calls += 1
            return (1, 1)

        def list_artifacts(self, _task_id):
            self.list_calls += 1
            return ()

    path_save = tmp_path / "persist-error"
    path_save.mkdir(parents=True)
    cfg_save = FactoryConfig(
        db_path=path_save / "factory.db",
        worktree_base_dir=path_save / "trees",
        brain_path=None,
        commands=VerificationCommands(),
        artifacts=ArtifactsConfig(
            root_dir=path_save / "artifacts", auto_prune_on_complete=True
        ),
    )
    store_save = SqliteTaskStore(cfg_save.db_path)
    store_save.initialize()
    notifier_save = Notifier()
    recording = RecordingArtifacts()
    orch_save = SddPipelineOrchestrator(
        store=store_save,
        worktree_manager=GitWorktreeManager(cfg_save.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=object(),
        notifier=notifier_save,
        artifact_store=recording,
    )
    store_save.create_task("t-save", str(path_save), "Save")
    store_save.transition_task("t-save", TaskStatus.RUNNING, current_stage="verify")
    store_save.save_verification_evidence(
        "t-save",
        serialize_verification_evidence(
            _visual_evidence(_visual_criterion("CA-1", "capture:uno"), captured_labels=("uno",))
        ),
    )

    def _broken_save(*_args, **_kwargs):
        raise RuntimeError("cannot persist evidence")

    monkeypatch.setattr(orch_save, "_save_task_evidence", _broken_save)
    cancelled_save = orch_save.cancel_task("t-save", reason="Stop", config=cfg_save)
    assert cancelled_save.status == TaskStatus.CANCELLED
    assert recording.delete_calls == 1
    assert recording.list_calls == 1
    assert any(e.event_type == "task_cancelled" for e in notifier_save.events)

    # Resolution errors are also isolated; best-effort fallback still uses provided config.
    import os

    from compass_factory.adapters.local_artifact_store import LocalArtifactStore

    path2 = tmp_path / "resolution-error"
    path2.mkdir(parents=True)
    cfg2 = FactoryConfig(
        db_path=path2 / "factory.db",
        worktree_base_dir=path2 / "trees",
        brain_path=None,
        commands=VerificationCommands(),
        artifacts=ArtifactsConfig(root_dir=path2 / "artifacts", auto_prune_on_complete=True),
    )
    store2 = SqliteTaskStore(cfg2.db_path)
    store2.initialize()
    art2 = LocalArtifactStore(cfg2.artifacts)
    orch2 = SddPipelineOrchestrator(
        store=store2,
        worktree_manager=GitWorktreeManager(cfg2.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=object(),
        artifact_store=art2,
        notifier=Notifier(),
    )
    store2.create_task("t2", str(path2), "T2")
    store2.transition_task("t2", TaskStatus.RUNNING, current_stage="verify")
    staging = art2.prepare_staging_dir("t2")
    (staging / "a.png").write_bytes(b"PNG")
    art2.collect_media_artifacts("t2", [staging])
    art2.cleanup_staging_dir("t2")
    store2.save_verification_evidence(
        "t2",
        serialize_verification_evidence(
            _visual_evidence(_visual_criterion("CA-1", "capture:uno"), captured_labels=("uno",))
        ),
    )
    def _broken_settings(*_args, **_kwargs):
        raise RuntimeError("bad config")

    monkeypatch.setattr(orch2, "_settings_of", _broken_settings)
    cancelled2 = orch2.cancel_task("t2", reason="Stop", config=cfg2)
    assert cancelled2.status == TaskStatus.CANCELLED
    # Resolution failure is isolated; best-effort fallback still uses the provided config.
    assert not os.path.exists(cfg2.artifacts.root_dir / "t2" / "a.png")


# T8 · CA-10 ----------------------------------------------------------------------


def test_failed_task_keeps_diagnostic_media_even_with_auto_prune_enabled(tmp_path: Path) -> None:
    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.core.models import ArtifactsConfig

    finished, receipt = _run_receipt_fixture(
        tmp_path,
        e2e_cmd=_png_script("one.png", fail=True),
        title="Vista [capture:one]",
        auto_prune=True,
    )
    assert finished.status == TaskStatus.FAILED
    assert {artifact.path for artifact in receipt.artifacts} == {"one.png"}
    assert all(artifact.diagnostic for artifact in receipt.artifacts)
    store = LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts"))
    assert store.resolve_artifact_path("task-receipt", "one.png").is_file()


def test_failed_task_can_transition_back_to_queued() -> None:
    from compass_factory.core.fsm import validate_status_transition

    validate_status_transition(TaskStatus.FAILED, TaskStatus.QUEUED)


def test_hygiene_prune_respects_retention_dry_run_and_recoverable_failed_protections(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime, timedelta

    from compass_factory.adapters.local_artifact_store import LocalArtifactStore
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.core.hygiene import WorktreeHygieneService
    from compass_factory.core.models import ArtifactsConfig

    class NoWorktrees:
        def list_worktrees(self, _repo):
            return ()

        def prune_metadata(self, _repo):
            return None

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    art_store = LocalArtifactStore(ArtifactsConfig(root_dir=tmp_path / "artifacts"))
    recovery_dir = tmp_path / "existing-worktree"
    recovery_dir.mkdir()

    def failed_task(task_id: str, *, days_old: int = 10, parked: bool = False, worktree=None):
        store.create_task(task_id, str(tmp_path), task_id)
        store.transition_task(task_id, TaskStatus.RUNNING, current_stage="check")
        store.transition_task(task_id, TaskStatus.FAILED, current_stage="check")
        old = (datetime.now(UTC) - timedelta(days=days_old)).isoformat()
        with store._connect() as conn:
            conn.execute("UPDATE tasks SET updated_at = ? WHERE task_id = ?", (old, task_id))
            if parked:
                conn.execute(
                    "UPDATE tasks SET parked_at = ?, parked_reason = 'recoverable' "
                    "WHERE task_id = ?",
                    (old, task_id),
                )
            if worktree is not None:
                conn.execute(
                    "UPDATE tasks SET worktree_path = ? WHERE task_id = ?",
                    (str(worktree), task_id),
                )
        art_store.save_diff_snapshot(task_id, f"diff --git a/{task_id}.py b/{task_id}.py\n+x\n")
        (tmp_path / "artifacts" / task_id / "shot.png").write_bytes(b"PNG")

    failed_task("recent-fail", days_old=1)
    failed_task("parked-fail", parked=True)
    failed_task("worktree-fail", worktree=recovery_dir)
    failed_task("eligible-fail")

    hygiene = WorktreeHygieneService(
        store=store, worktree_manager=NoWorktrees(), artifact_store=art_store
    )
    dry = hygiene.prune([tmp_path], retention_days=7, dry_run=True)
    assert dry.dry_run is True
    assert dry.artifacts_pruned == 1
    assert set(art_store.list_task_ids()) == {
        "recent-fail",
        "parked-fail",
        "worktree-fail",
        "eligible-fail",
    }
    # Specific artifact retention protects the old failed task.
    protected = hygiene.prune([tmp_path], retention_days=0, artifact_retention_days=30)
    assert protected.artifacts_pruned == 0
    assert "eligible-fail" in art_store.list_task_ids()

    real = hygiene.prune(
        [tmp_path],
        retention_days=7,
        artifact_retention_days=7,
        dry_run=False,
    )
    assert real.artifacts_pruned == 1
    assert "eligible-fail" not in art_store.list_task_ids()
    for kept in ("recent-fail", "parked-fail", "worktree-fail"):
        assert kept in art_store.list_task_ids()


def test_gate_persists_visual_rules_with_missing_capture_for_green_current_receipt(
    tmp_path: Path,
) -> None:
    brief = (
        "Algo\n```contrato\n"
        "version: 2\n"
        "resultado: Vista contractual\n"
        "criterios:\n"
        "  - id: CA-1\n"
        "    texto: Vista contractual.\n"
        "    prueba: visual-check\n"
        "    objetivo: capture:uno,capture:dos\n"
        "    esencial: sí\n"
        "alcance:\n"
        "  permitir: [app.py]\n"
        "```\n"
    )
    finished, receipt = _run_receipt_fixture(
        tmp_path,
        e2e_cmd=_png_script("uno.png"),
        title="Vista contractual",
        context_brief=brief,
    )
    assert finished.status in {TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED}
    assert receipt.captured_labels == ("uno",)
    assert receipt.missing_captures == ("dos",)
    assert "criteria:essential-visual-check" in receipt.triggered_risk_rules
    assert "evidence:missing-capture" in receipt.triggered_risk_rules
    pr = format_pr_evidence_markdown(receipt)
    assert "revisión visual" in pr.lower()
    assert "evidence:missing-capture" in pr
    assert "`dos`" in pr
