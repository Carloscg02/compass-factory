from pathlib import Path
from shutil import copyfile

import pytest

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.acceptance import evaluate
from compass_factory.core.models import StageCheckReport

PILOT = Path(__file__).resolve().parents[1] / "examples" / "acceptance"


@pytest.mark.parametrize(
    ("variant", "status", "scenario_statuses"),
    [
        ("candidate.py", "pass", ("pass", "pass", "pass")),
        ("fixtures/stale.py", "fail", ("pass", "fail", "pass")),
        ("fixtures/witness_loss.py", "fail", ("pass", "pass", "fail")),
    ],
)
def test_acceptance_detects_healthy_but_wrong_deployments(
    tmp_path: Path, variant: str, status: str, scenario_statuses: tuple[str, ...]
) -> None:
    copyfile(PILOT / variant, tmp_path / "candidate.py")
    config = CascadeConfigLoader().load(PILOT)
    checker = SubprocessChecker()

    def run(command: str) -> StageCheckReport:
        return checker.run_commands(
            tmp_path,
            [command],
            config.commands,
            10,
            extra_env={"COMPASS_ACCEPTANCE_PILOT_VERIFIER": str(PILOT / "verify.py")},
        )

    receipt = evaluate(config.acceptance, run)

    assert receipt.mode == "shadow"
    assert receipt.status == status
    assert [(result.id, result.status) for result in receipt.results] == list(
        zip(
            ("service-healthy", "expected-revision", "local-witness-preserved"),
            scenario_statuses,
            strict=True,
        )
    )
