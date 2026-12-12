import shlex
import sys
from pathlib import Path
from shutil import copytree, ignore_patterns

import pytest

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.acceptance import evaluate
from compass_factory.core.models import StageCheckReport

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "examples" / "factory-shadow"


@pytest.mark.parametrize(
    ("ignore_dependencies", "observation", "status"),
    [
        (False, "parent independent idle child", "pass"),
        (True, "parent child independent idle", "fail"),
    ],
)
def test_factory_shadow_observes_candidate_queue(
    tmp_path: Path, ignore_dependencies: bool, observation: str, status: str
) -> None:
    candidate = tmp_path / "candidate"
    copytree(ROOT / "src", candidate / "src", ignore=ignore_patterns("__pycache__"))
    if ignore_dependencies:
        # Mutate only this copy. Keep the query valid but let blocked tasks run early.
        store = candidate / "src" / "compass_factory" / "adapters" / "sqlite_store.py"
        source = store.read_text(encoding="utf-8")
        broken = source.replace(
            "t.depends_on_task_id IS NULL OR dep.status = ?", "1 OR dep.status = ?"
        )
        assert broken != source
        store.write_text(broken, encoding="utf-8")

    policy = (PILOT / "acceptance.yaml").read_text(encoding="utf-8")
    # Resolve the two paths supplied by the verification container on the test host.
    policy = policy.replace("/usr/bin/python3", shlex.quote(sys.executable))
    policy = policy.replace("/opt/factory-shadow.py", shlex.quote(str(PILOT / "verify.py")))
    (tmp_path / "factory.yaml").write_text(policy, encoding="utf-8")
    config = CascadeConfigLoader().load(tmp_path)

    observations = []

    def run(command: str) -> StageCheckReport:
        report = SubprocessChecker().run_commands(candidate, [command], config.commands, 10)
        observations.append((report.results[0].exit_code, report.results[0].stdout.strip()))
        return report

    before = {p: p.read_bytes() for p in candidate.rglob("*") if p.is_file()}
    receipt = evaluate(config.acceptance, run)
    assert receipt.mode == "shadow"
    assert observations == [(0, observation)]
    assert receipt.status == status
    assert {p: p.read_bytes() for p in candidate.rglob("*") if p.is_file()} == before
