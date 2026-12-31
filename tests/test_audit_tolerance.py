"""Spec 65: surplus rows in a review neither hide a blocker nor authorize anything. No inference."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_review_breaker import Lab, finding, rejected

from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.audit_findings import (
    builder_context,
    inconclusive_error,
    review,
    review_summary,
)
from compass_factory.core.delivery_usage import summarize_usage
from compass_factory.core.models import (
    RoleRoutingConfig,
    RunResult,
    RunStatus,
    TaskStatus,
    WorktreeSnapshot,
)
from compass_factory.core.retry import classify_failure_cause


def tree(source: str) -> WorktreeSnapshot:
    return WorktreeSnapshot("head", {"app.py": source.encode()}, {})


def check(scenario: str, **changes) -> dict:
    row = dict(scenario=scenario, location="app.py:1", observed="ok", evidence=f"{scenario} => ok")
    return {**row, **changes}


def report(blockers=(), verified=(), verdict="REQUEST_CHANGES") -> str:
    body = dict(blockers=list(blockers), suggestions=[], verified=list(verified))
    return f"AUDIT_V1: {json.dumps(body)}\nVERDICT: {verdict}"


# Same shape as task-a482b61388: one real defect and six general checks on a first review.
SURPLUS = [check(f"general check {n}") for n in range(6)]
INCIDENT = report([finding("stale-selection")], SURPLUS)


# CA-1 -----------------------------------------------------------------------------------------


def test_surplus_checks_do_not_hide_a_valid_blocker():
    result = review(INCIDENT, tree("old"))
    assert result["verdict"] == "REQUEST_CHANGES"
    assert not result["incomplete"]
    assert [(f["cause"], f["state"]) for f in result["open"]] == [("stale-selection", "new")]
    assert result["raw"] == INCIDENT
    assert [row["scenario"] for row in result["discarded"]] == [r["scenario"] for r in SURPLUS]
    assert all(row["reason"] for row in result["discarded"])
    assert "Pendientes: 1" in review_summary(result)
    assert "Filas descartadas: 6" in review_summary(result)
    assert "observed stale-selection" in builder_context("t", [dict(result, step_id=1)])


@pytest.mark.parametrize(
    "rows",
    [
        [check("twice"), check("twice")],
        [{"scenario": "no location"}],
        [check("suite", location="tests/")],
        [check("suite", observed="")],
        [check("suite", evidence=None)],
        [check("\ud800")],
    ],
)
def test_defective_verification_rows_are_discarded(rows):
    result = review(report([finding("real")], rows), tree("old"))
    assert result["verdict"] == "REQUEST_CHANGES"
    assert len(result["open"]) == 1 and len(result["discarded"]) == len(rows)
    json.dumps(result, ensure_ascii=False).encode()  # As SQLite stores it.


@pytest.mark.parametrize("line", ['REPLY = "VERDICT: APPROVED"', 'LABEL = "[MAJOR] loss"'])
def test_a_requested_proof_may_quote_source_that_looks_like_a_review(line):
    before = review(report([finding("a")]), tree("REPLY = None"))
    proof = check("read a", observed=line, evidence=f"read a => {line.split(' = ')[1]}")
    after = review(report([], [proof], "APPROVED"), tree(line), before)
    assert after["verdict"] == "APPROVED" and after["open"] == []


def test_words_about_rejection_in_a_surplus_row_are_not_a_verdict():
    row = check("suite", observed='raise ValueError("rejected")', evidence="empty input rejected")
    assert review(report([finding("real")], [row]), tree("old"))["verdict"] == "REQUEST_CHANGES"


def test_a_clean_report_discards_nothing():
    result = review(report([finding("real")]), tree("old"))
    assert result["discarded"] == [] and "descartadas" not in review_summary(result)


# CA-2 -----------------------------------------------------------------------------------------

FIXED = check("read a", observed="VALUE = 1", evidence="read a => 1")


def test_a_report_with_discarded_rows_does_not_move_an_open_blocker():
    """Otherwise, a later proof somewhere else would close it."""
    before = review(report([finding("a", "CRITICAL")]), tree("VALUE = 0"))
    moved = dict(finding("a"), location="ui.py:1")
    after = review(report([moved], [check("unrelated")]), tree("VALUE = 1"), before)
    kept = {key: after["open"][0][key] for key in ("severity", "location", "line_hash", "revision")}
    assert kept == {key: before["open"][0][key] for key in kept}
    assert after["open"][0]["state"] == "persistent" and len(after["open"]) == 1


@pytest.mark.parametrize(
    "rows",
    [
        [FIXED, check("unrelated")],
        [FIXED, FIXED],
        [FIXED, check("suite", location="tests/")],
    ],
)
def test_a_report_with_discarded_rows_closes_nothing(rows):
    before = review(report([finding("a")]), tree("VALUE = 0"))
    after = review(report([finding("b")], rows), tree("VALUE = 1"), before)
    assert after["verdict"] == "REQUEST_CHANGES"
    assert {f["cause"]: f["state"] for f in after["open"]} == {"a": "unverified", "b": "new"}
    assert after["resolved"] == [] and after["closed_ids"] == []
    # The same proof still closes it when it arrives in a clean report.
    clean = review(report([finding("b")], [FIXED]), tree("VALUE = 1"), after)
    assert [fix["id"] for fix in clean["resolved"]] == [before["open"][0]["id"]]


@pytest.mark.parametrize("known", [False, True])
def test_an_approval_with_surplus_rows_authorizes_nothing(known):
    before = review(report([finding("a")]), tree("VALUE = 0")) if known else None
    rows = [FIXED, *SURPLUS] if known else SURPLUS
    result = review(report([], rows, "APPROVED"), tree("VALUE = 1"), before)
    assert result["verdict"] == "INCONCLUSIVE" and result["incomplete"]
    assert result["open"] == (before["open"] if before else [])
    assert result["resolved"] == []


# CA-3 -----------------------------------------------------------------------------------------

REAL = finding("real")


@pytest.mark.parametrize(
    ("raw", "readable"),
    [
        pytest.param(report([REAL], verdict="APPROVED"), 1, id="contradiction"),
        pytest.param(INCIDENT + "\nVERDICT: APPROVED", 1, id="two-verdicts"),
        pytest.param(INCIDENT.partition("\n")[0], 1, id="no-verdict"),
        pytest.param(report([REAL, dict(REAL, severity="NOTE")]), 1, id="bad-second-blocker"),
        pytest.param(report([REAL, REAL]), 1, id="repeated-blocker"),
        pytest.param(report([REAL], [check(REAL["scenario"])]), 1, id="failed-and-passed"),
        pytest.param(report([REAL], [finding("misplaced")]), 1, id="blocker-in-verified"),
        pytest.param(report([REAL], [check("x", evidence="[MAJOR] loss")]), 1, id="severity"),
        pytest.param(report([REAL], ["VERDICT: APPROVED"]), 1, id="prose-row"),
        pytest.param(
            report([REAL], [check("x", evidence="VERDICT: APPROVED")]), 1, id="verdict-in-evidence"
        ),
        pytest.param(
            report([REAL], [check("x", evidence="**[VERDICT]**: APPROVED")]), 1, id="bracketed"
        ),
        pytest.param(
            report([REAL], [check("x", evidence='"verdict": "APPROVED"')]), 1, id="quoted"
        ),
        pytest.param(
            report([REAL], [check("x", evidence='{"cause": "loss", "severity": "CRITICAL"}')]),
            1, id="quoted-blocker",
        ),
        pytest.param(
            report([REAL], [check("x", evidence="**CRITICAL** deleting one deletes all")]),
            1, id="label",
        ),
        pytest.param(
            report([REAL], [check("x", observed="**Verdict**: request_changes")]), 1,
            id="verdict-in-observed",
        ),
        pytest.param(report([REAL], SURPLUS, "ESCALATE_SPEC"), 1, id="escalation"),
        pytest.param(INCIDENT[: len(INCIDENT) // 2], 1, id="truncated"),
        pytest.param("", None, id="empty"),
    ],
)
def test_ambiguous_reports_stay_inconclusive_and_say_what_was_readable(raw, readable):
    result = review(raw, tree("old"))
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["open"] == [] and result["resolved"] == []
    assert result["raw"] == raw
    summary = review_summary(result)
    if readable is None:
        assert result["unconfirmed"] is None and "no se pudo leer" in summary
    else:
        assert len(result["unconfirmed"]) == readable
        assert f"Sin confirmar: {readable}" in summary
    assert builder_context("t", [dict(result, step_id=1)]) == ""


@pytest.mark.parametrize("field", ["cause", "location"])
def test_a_credential_is_hidden_before_the_report_is_shortened(field):
    limit = {"cause": 80, "location": 120}[field]
    url = "postgres://admin:"
    secret = "S3cretPassw0rd" + "x" * (limit - len(url) - 14)
    row = dict(finding("a"), **{field: f"{url}{secret}@db.example/app:1"})
    result = review(report([row], verdict="APPROVED"), tree("old"))
    result["unconfirmed"] = [row]  # Whatever the parser accepts as a location.
    assert "S3cret" not in inconclusive_error(result, "review")


def test_the_reason_of_a_discarded_row_does_not_keep_half_a_credential():
    url = "postgres://admin:"
    row = check(url + "S3cretPassw0rd" + "x" * (200 - len(url) - 14) + "@db.example/app")
    result = review(report([finding("real")], [row]), tree("old"))
    assert "S3cret" not in json.dumps(result["discarded"])


def test_an_indented_report_keeps_its_readable_blockers():
    result = review("  " + report([finding("real")], verdict="APPROVED"), tree("old"))
    assert result["verdict"] == "INCONCLUSIVE" and len(result["unconfirmed"]) == 1


def test_an_interrupted_review_keeps_its_readable_blocker_unconfirmed():
    before = review(report([finding("a")]), tree("VALUE = 0"))
    result = review(INCIDENT, tree("VALUE = 1"), before, interrupted=True)
    assert result["verdict"] == "INCONCLUSIVE" and result["open"] == before["open"]
    assert [f["cause"] for f in result["unconfirmed"]] == ["stale-selection"]


# CA-4 and CA-5 --------------------------------------------------------------------------------


class OddLab(Lab):
    """The same scripted agents under the ODD stage names."""

    ALIASES = {"explore": "spec", "implement": "build", "review": "code_audit"}

    def __init__(self, tmp_path, **script) -> None:
        stages = FileWorkflowLoader().load("odd").stages
        roles = {
            role: RoleRoutingConfig("fake", role)
            for role in ("explorer", "worker", "reviewer", "spec_writer", "builder", "auditor")
        }
        super().__init__(
            tmp_path,
            stages=tuple(s for s in stages if s.id != "consolidate"),
            roles=roles,
            **script,
        )

    def run(self, req) -> RunResult:
        name = req.prompt.split("Stage: ", 1)[1].split()[0]
        alias = self.ALIASES.get(name, name)
        prompt = req.prompt.replace(f"Stage: {name}", f"Stage: {alias}", 1)
        return super().run(replace(req, prompt=prompt))


FLOWS = pytest.mark.parametrize("flow", [Lab, OddLab], ids=["sdd", "odd"])


@FLOWS
def test_the_incident_reaches_the_builder_without_another_audit(tmp_path, flow):
    fixed = report([], [check("read stale-selection", observed="VALUE = 2",
                              evidence="read stale-selection => 2")], "APPROVED")
    lab = flow(tmp_path, audits=[INCIDENT, fixed])
    done = lab.start()
    assert done.status not in {TaskStatus.FAILED, TaskStatus.PAUSED_COOLDOWN}, done.error
    assert lab.calls.count("build") == 2 and lab.calls.count("code_audit") == 2
    assert "observed stale-selection" in lab.prompts["build"][1]
    assert "general check" not in lab.prompts["build"][1]
    first, second = lab.store.list_audit_reports(lab.task_id)
    assert first["verdict"] == "REQUEST_CHANGES" and len(first["discarded"]) == 6
    assert second["verdict"] == "APPROVED" and len(second["resolved"]) == 1
    # What was discarded is never lost: the next review does not rely on this one.
    assert second["scope"]["mode"] == "full" and "descartadas" in second["scope"]["reason"]


@pytest.mark.parametrize("repeated", [False, True], ids=["new", "persistent"])
def test_a_report_with_discarded_rows_is_not_refuted(tmp_path, repeated):
    """Refuting it could make an earlier finding disappear without any proof."""
    first = [report([finding("stale-selection")])] if repeated else []
    lab = OddLab(tmp_path, audits=[*first, INCIDENT, report([], verdict="APPROVED")])
    lab.cfg = replace(
        lab.cfg, roles={**lab.cfg.roles, "refuter": RoleRoutingConfig("fake", "refuter")}
    )
    agent, examined = lab.run, []

    def run(req):
        if "REFUTE_V1" not in req.prompt:
            return agent(req)
        examined.append(lab.calls.count("code_audit"))
        found = review(INCIDENT, tree("old"))["open"][0]["id"]
        outcome = "corroborated" if repeated else "refuted"
        row = dict(finding_id=found, outcome=outcome, reason="guard")
        output = "REFUTE_V1: " + json.dumps({"results": [row]})
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=output)

    lab.run = run
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "encargo", lab.cfg, enable_refuter=True
    ).task_id
    stopped = lab.go()
    assert stopped.status == TaskStatus.FAILED
    assert examined == ([1] if repeated else [])
    # The approval that came later proves nothing about the finding, so it is still open.
    open_now = lab.store.list_audit_reports(lab.task_id)[-1]["open"]
    assert [f["cause"] for f in open_now] == ["stale-selection"]


@FLOWS
def test_surplus_rows_do_not_loosen_the_breaker(tmp_path, flow):
    second = rejected(finding("b"), fixed={"a": 2, "never reported": 2})
    lab = flow(tmp_path, audits=[rejected(finding("a")), second])
    paused = lab.start()
    assert paused.status == TaskStatus.FAILED and lab.calls.count("build") == 2
    assert "no_progress" in lab.diagnose().pause["reasons"]


@FLOWS
@pytest.mark.parametrize(
    "cause",
    ["real", "cooldown-429", "usage limit reached", "deliver_pr", "merge conflict with main"],
)
def test_an_inconclusive_audit_is_repeated_and_shows_the_blocker(tmp_path, flow, cause):
    lab = flow(tmp_path, audits=[report([finding(cause)], verdict="APPROVED")])
    failed = lab.start()
    assert failed.status == TaskStatus.FAILED
    assert failed.error.startswith("Auditoría inconclusa:")
    assert f"1. [MAJOR] {cause} (app.py:1)" in failed.error
    assert f"observed {cause}" not in failed.error
    assert lab.calls.count("build") == 1 and lab.calls.count("code_audit") == 1
    step = [s for s in lab.store.list_step_runs(lab.task_id) if s.status == "failure"][-1]
    assert "Sin confirmar: 1" in step.summary
    diagnosis = lab.diagnose()
    assert diagnosis.failure_cause.value == "audit"
    assert diagnosis.recommended_stage == step.stage_id
    # What the reviewer wrote is not a quota signal of its provider.
    assert all(a["quota"] == "none" for a in summarize_usage([step])["attempts"])


@pytest.mark.parametrize("status", [RunStatus.SUCCESS, RunStatus.TIMEOUT])
def test_a_later_clean_review_recovers_the_same_build(tmp_path, status):
    cut = RunResult(status=status, exit_code=0 if status == RunStatus.SUCCESS else 124,
                    output=INCIDENT[:80])
    lab = Lab(tmp_path, audits=[cut, report([], verdict="APPROVED")])
    failed = lab.start()
    assert "no se pudo leer" in failed.error
    assert classify_failure_cause(failed, [], lab.cfg.stages).value == "audit"
    lab.orch.retry_task(lab.task_id, target_stage="code_audit", config=lab.cfg)
    assert lab.go().status != TaskStatus.FAILED
    assert lab.calls.count("build") == 1 and lab.calls.count("code_audit") == 2


# -- a report is not lost because of what surrounds it (task-45169902be) --------------------------

SUMMARY = "### Review summary\n\nI read `app.py` and its tests.\n\n"


def test_the_real_report_that_was_lost_is_read():
    raw = (Path(__file__).parent / "fixtures/review_with_summary.txt").read_text()
    result = review(raw, tree("old"))
    assert result["verdict"] == "REQUEST_CHANGES" and not result["incomplete"]
    assert [item["cause"] for item in result["open"]] == [
        "docker-preflight-skips-daemon-probe",
        "preflight-blocks-on-skipped-brain-stage",
        "preflight-skips-unconfigured-stage-role",
    ]
    assert result["raw"] == raw


@pytest.mark.parametrize("verdict", ["REQUEST_CHANGES", "APPROVED"])
@pytest.mark.parametrize(
    "wrap",
    [
        lambda text: SUMMARY + text,
        lambda text: f"```text\n{text}\n```",
        lambda text: text.replace("\nVERDICT", "\n\nVERDICT"),
        lambda text: f"{text.splitlines()[-1]}\n\n{text}",
        lambda text: f"No CRITICAL, HIGH or MAJOR defects found.\n- **Blockers**: none\n{text}",
    ],
)
def test_what_surrounds_a_report_does_not_lose_it(wrap, verdict):
    blockers = [finding("lost")] if verdict == "REQUEST_CHANGES" else []
    result = review(wrap(report(blockers, verdict=verdict)), tree("old"))
    assert result["verdict"] == verdict and len(result["open"]) == len(blockers)


@pytest.mark.parametrize(
    "prose",
    [
        "MAJOR: it loses data",
        "**[CRITICAL]** it loses data",
        "There is a MAJOR defect in app.py",
        "Severity: high",
        "I would say REQUEST_CHANGES",
        "There is a MAJOR defect: the endpoint has no authentication.",
        "1. CRITICAL - deletes the table without a backup",
        "| MAJOR | no locking |",
        "High severity issue: SQL injection in a.py",
        "### Critical bug\nIt loses data.",
        "**Blockers (1)**\nIt loses data.",
        "I found a major security bug",
        "NOT APPROVED",
        "CRÍTICO: borra datos",
        "M\u0410JOR: it loses data",
        "MA\u200bJOR: it loses data",
        "No, critical defect found",
        "No critical defects found. Major: it loses data",
        "No critical defects found, but it loses major data",
        "0 critical, 1 major",
        "- **Blockers**: none of the checks pass",
        "**Findings (blockers):**\n1. It loses data.",
        "**Findings (blockers):**\n\nNone of the checks pass.",
        "**Non-blocking observations:**\n- A major defect",
        "No hay bloqueos, pero sí un defecto grave",
        "VERDICT: REQUEST_CHANGES",
        '{"blockers": [1]}',
        'AUDIT_V1: {"blockers":[],"suggestions":[],"verified":[]}',
        "audit_v2: other",
    ],
)
def test_an_approval_is_not_read_if_what_precedes_it_says_otherwise(prose):
    result = review(f"{prose}\n{report(verdict='APPROVED')}", tree("old"))
    assert result["verdict"] == "INCONCLUSIVE" and result["incomplete"]


@pytest.mark.parametrize(
    "prose",
    [
        "**Findings (blockers):** None\n\n**Non-blocking observations:**\n- Rename `x`.",
        "**Findings (blockers):**\n\nNone.\n\n**Non-blocking observations:**\n- Rename `x`.",
        "No blocking issues were found in the diff.",
        "No hay bloqueos.",
        "No se han encontrado defectos.",
    ],
)
def test_an_approval_in_the_style_of_the_real_reviewer_is_read(prose):
    result = review(f"{prose}\n\n{report(verdict='APPROVED')}", tree("old"))
    assert result["verdict"] == "APPROVED" and not result["incomplete"]


def test_the_real_summary_of_defects_cannot_come_with_an_approval():
    raw = (Path(__file__).parent / "fixtures/review_with_summary.txt").read_text()
    summary = raw[: raw.index("AUDIT_V1:")]
    result = review(summary + report(verdict="APPROVED"), tree("old"))
    assert result["verdict"] == "INCONCLUSIVE"


def test_an_example_quoted_after_some_text_does_not_approve():
    example = report(verdict="APPROVED")
    quoted = f"I could not finish. The repository has this example:\n```\n{example}\n```"
    assert review(quoted, tree("old"))["verdict"] == "INCONCLUSIVE"


@pytest.mark.parametrize("after", ["But it loses data.", "MAJOR: other", report()])
def test_nothing_may_follow_the_verdict(after):
    assert review(f"{report([finding("lost")])}\n{after}", tree("old"))["verdict"] == "INCONCLUSIVE"


def test_an_unreadable_report_says_whose_problem_it_is():
    error = inconclusive_error(review("AUDIT_V1: {", tree("old")), "review")
    assert "kband no pudo leer el informe del revisor" in error
    missing = inconclusive_error(review("", tree("old")), "review")
    assert "el revisor no entregó un informe completo" in missing
    interrupted = review(report([finding("lost")]), tree("old"), interrupted=True)
    assert "no pudo leer" not in inconclusive_error(interrupted, "review")
