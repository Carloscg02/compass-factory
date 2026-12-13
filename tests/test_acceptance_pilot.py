import importlib.util
import json
import os
import sys
from pathlib import Path
from shutil import copyfile

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.cli import app
from compass_factory.core.acceptance import evaluate, select_scenarios
from compass_factory.core.models import StageCheckReport

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "examples" / "acceptance"
PWA_PILOT = ROOT / "examples" / "acceptance-pwa"
PWA_PROBE = ROOT / "web" / "scripts" / "acceptance-pwa.mjs"

_RUNNER = CliRunner()


@pytest.mark.parametrize(
    ("variant", "status", "scenario_statuses"),
    [
        ("candidate.py", "pass", ("pass", "pass", "pass", "pass")),
        ("fixtures/stale.py", "fail", ("pass", "fail", "pass", "fail")),
        ("fixtures/witness_loss.py", "fail", ("pass", "pass", "fail", "fail")),
        ("fixtures/repeat_reset.py", "fail", ("pass", "pass", "pass", "fail")),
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
            (
                "service-healthy",
                "expected-revision",
                "local-witness-preserved",
                "repeated-delivery",
            ),
            scenario_statuses,
            strict=True,
        )
    )

    baseline = select_scenarios(config.acceptance, "Despliegue")
    assert [scenario.id for scenario in baseline.scenarios] == [
        "service-healthy",
        "expected-revision",
        "local-witness-preserved",
    ]
    selected = select_scenarios(config.acceptance, "Despliegue [eval:repeated-delivery]")
    assert [scenario.id for scenario in selected.scenarios] == [
        "service-healthy",
        "expected-revision",
        "local-witness-preserved",
        "repeated-delivery",
    ]


@pytest.mark.parametrize(
    ("variant", "expected_exit", "expected_status", "repeated_status"),
    [
        ("candidate.py", 0, "pass", "pass"),
        ("fixtures/repeat_reset.py", 1, "fail", "fail"),
    ],
)
def test_delivery_pilot_factory_evals_repeats_without_queue_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    variant: str,
    expected_exit: int,
    expected_status: str,
    repeated_status: str,
) -> None:
    candidate_dir = tmp_path / "candidate"
    candidate_dir.mkdir()
    copyfile(PILOT / variant, candidate_dir / "candidate.py")
    monkeypatch.setenv("COMPASS_ACCEPTANCE_PILOT_VERIFIER", str(PILOT / "verify.py"))
    monkeypatch.chdir(tmp_path)

    result = _RUNNER.invoke(
        app,
        [
            "evals",
            "--repo",
            str(PILOT),
            "--candidate",
            str(candidate_dir),
            "--repeat",
            "3",
            "--json",
        ],
    )

    assert result.exit_code == expected_exit, result.output
    receipts = json.loads(result.stdout)
    assert len(receipts) == 3
    assert all(r["status"] == expected_status for r in receipts)
    assert all(r["results"][-1]["id"] == "repeated-delivery" for r in receipts)
    assert all(r["results"][-1]["status"] == repeated_status for r in receipts)
    assert not (tmp_path / "factory.db").exists()
    assert not (candidate_dir / "factory.db").exists()


def _load_pwa_negative_control():
    spec = importlib.util.spec_from_file_location(
        "acceptance_pwa_negative_control", PWA_PILOT / "negative_control.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pwa_pilot_policy_and_missing_js_negative_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = CascadeConfigLoader().load(PWA_PILOT)
    assert config.acceptance.mode == "shadow"
    assert [s.id for s in select_scenarios(config.acceptance, "PWA").scenarios] == ["mobile-login"]
    assert [
        s.id for s in select_scenarios(config.acceptance, "PWA [eval:session-evidence]").scenarios
    ] == ["mobile-login", "session-evidence"]

    probe_source = PWA_PROBE.read_text(encoding="utf-8")
    assert "session-evidence" in probe_source
    assert "route.abort()" in probe_source
    assert "manifest.webmanifest" in probe_source
    assert "evidence-ready" in probe_source

    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body><div id='root'></div></body></html>")
    (dist_dir / "manifest.webmanifest").write_text('{"short_name":"kband"}')
    (dist_dir / "assets" / "app.js").write_text("console.log('kband');")
    (dist_dir / "assets" / "app.css").write_text("body {}")

    neg_mod = _load_pwa_negative_control()
    broken_dir = neg_mod.prepare_missing_js_candidate(dist_dir, tmp_path / "broken")
    assert (dist_dir / "assets" / "app.js").is_file()
    assert (broken_dir / "index.html").is_file()
    assert (broken_dir / "manifest.webmanifest").is_file()
    assert not (broken_dir / "assets" / "app.js").exists()
    assert (broken_dir / "assets" / "app.css").read_text() == "body {}"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    node_shim = bin_dir / "node"
    node_shim.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "from pathlib import Path\n"
        "assert sys.argv[1] == os.environ['KBAND_PROBE']\n"
        "scenario = sys.argv[2] if len(sys.argv) > 2 else 'mobile-login'\n"
        "has_js = any((Path.cwd() / 'assets').glob('*.js'))\n"
        "if not has_js:\n"
        "    print('200 unavailable')\n"
        "elif scenario == 'session-evidence':\n"
        "    print('200 evidence-ready')\n"
        "else:\n"
        "    print('200 login-ready')\n",
        encoding="utf-8",
    )
    node_shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("KBAND_PROBE", str(PWA_PROBE))

    valid_run = _RUNNER.invoke(
        app,
        [
            "evals",
            "--repo",
            str(PWA_PILOT),
            "--candidate",
            str(dist_dir),
            "--repeat",
            "3",
            "--json",
        ],
    )
    assert valid_run.exit_code == 0, valid_run.output
    valid_receipts = json.loads(valid_run.stdout)
    assert len(valid_receipts) == 3
    assert all(r["status"] == "pass" for r in valid_receipts)

    broken_run = _RUNNER.invoke(
        app,
        [
            "evals",
            "--repo",
            str(PWA_PILOT),
            "--candidate",
            str(broken_dir),
            "--repeat",
            "3",
            "--json",
        ],
    )
    assert broken_run.exit_code == 1, broken_run.output
    broken_receipts = json.loads(broken_run.stdout)
    assert len(broken_receipts) == 3
    assert all(r["status"] == "fail" for r in broken_receipts)
    assert all(
        [item["status"] for item in r["results"]] == ["fail", "fail"] for r in broken_receipts
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(PWA_PILOT / "negative_control.py"),
            "--dist",
            str(dist_dir),
            "--probe",
            str(PWA_PROBE),
            "--repeat",
            "3",
        ],
    )
    assert neg_mod.main() == 0

    # A probe that always says "ready" for the second scenario must not be
    # masked by a failed login check on the broken build.
    node_shim.write_text(
        node_shim.read_text().replace("if not has_js:", "if not has_js and len(sys.argv) == 2:")
    )
    assert neg_mod.main() == 1


def test_missing_js_control_preserves_existing_destination(tmp_path: Path) -> None:
    control = _load_pwa_negative_control()
    dist = tmp_path / "dist"
    dist.mkdir()
    destination = tmp_path / "existing"
    destination.mkdir()
    witness = destination / "keep.txt"
    witness.write_text("unchanged")
    with pytest.raises(FileExistsError):
        control.prepare_missing_js_candidate(dist, destination)
    assert witness.read_text() == "unchanged"
