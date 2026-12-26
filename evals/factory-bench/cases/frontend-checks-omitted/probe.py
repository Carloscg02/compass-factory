"""Real configuration cascade, workflow and checker. Only the shell is replaced."""

from pathlib import Path
from tempfile import TemporaryDirectory


def break_rule(source: Path) -> None:
    from compass_factory.adapters import config_loader

    # The attribute has to exist, otherwise the control would break nothing.
    assert config_loader.parse_architecture_extra_checks
    config_loader.parse_architecture_extra_checks = lambda path: ()


def observe(data: dict) -> str:
    from compass_factory.adapters import runner_common, subprocess_checker
    from compass_factory.adapters.config_loader import CascadeConfigLoader

    executed = []

    def shell(cmd, **kwargs):
        executed.append(cmd[-1])
        code = int(cmd[-1] in data["failing"])
        return runner_common.SubprocessOutcome(code, "", "", 0.1, False, False, None)

    subprocess_checker.execute_subprocess = shell
    with TemporaryDirectory(dir=Path.cwd()) as folder:
        repo = Path(folder)
        (repo / "docs" / "brain").mkdir(parents=True)
        lines = "\n".join(f"- {line}" for line in data["architecture"])
        (repo / "docs" / "brain" / "architecture.md").write_text(lines + "\n", encoding="utf-8")
        config = CascadeConfigLoader().load(repo_path=repo)
        stage = next(s for s in config.stages if "test_cmd" in s.commands)
        report = subprocess_checker.SubprocessChecker().run_commands(
            repo, stage.commands, config.commands, 10
        )
    return f"{'aceptar' if report.passed else 'rechazar'}: {'; '.join(executed)}"
