from __future__ import annotations

import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _ruff_binary() -> Path:
    candidate = Path(sys.executable).with_name("ruff")
    assert candidate.is_file(), "ruff binary must exist next to the test interpreter"
    return candidate.resolve()


def _project_copy(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    shutil.copy2(PROJECT_ROOT / "pyproject.toml", root / "pyproject.toml")
    return root


def _write(root: Path, relative: str, content: str) -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(textwrap.dedent(content), encoding="utf-8")
    return target


def _ruff(root: Path, *targets: Path) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
    proc = subprocess.run(
        [
            str(_ruff_binary()),
            "check",
            "--no-cache",
            "--output-format",
            "json",
            "--",
            *(str(target.relative_to(root)) for target in targets),
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode in (0, 1), proc.stderr
    return proc, json.loads(proc.stdout or "[]")


def test_core_direct_adapter_import_gets_tid251_with_ports_guidance(tmp_path: Path) -> None:
    root = _project_copy(tmp_path)
    target = _write(
        root,
        "src/compass_factory/core/direct.py",
        """\
        import compass_factory.adapters.sqlite_store

        STORE = compass_factory.adapters.sqlite_store
        """,
    )

    proc, findings = _ruff(root, target)

    assert proc.returncode == 1
    tid = [finding for finding in findings if finding["code"] == "TID251"]
    assert any(finding["location"]["row"] == 1 for finding in tid)
    for finding in tid:
        assert Path(finding["filename"]).resolve() == target.resolve()
        assert "puertos" in finding["message"].lower()
        assert "compass_factory.ports" in finding["message"]


def test_nested_core_from_adapter_import_gets_tid251(tmp_path: Path) -> None:
    root = _project_copy(tmp_path)
    target = _write(
        root,
        "src/compass_factory/core/nested/thing.py",
        """\
        from compass_factory.adapters.sqlite_store import SqliteTaskStore

        STORE: SqliteTaskStore | None = None
        """,
    )

    proc, findings = _ruff(root, target)

    assert proc.returncode == 1
    tid = [finding for finding in findings if finding["code"] == "TID251"]
    assert len(tid) == 1
    assert Path(tid[0]["filename"]).resolve() == target.resolve()
    assert tid[0]["location"]["row"] == 1
    assert "puertos" in tid[0]["message"].lower()
    assert "compass_factory.ports" in tid[0]["message"]


def test_replacing_adapter_import_with_port_removes_tid251(tmp_path: Path) -> None:
    root = _project_copy(tmp_path)
    target = _write(
        root,
        "src/compass_factory/core/store.py",
        """\
        from compass_factory.adapters.sqlite_store import SqliteTaskStore

        STORE: SqliteTaskStore | None = None
        """,
    )

    _, rejected = _ruff(root, target)
    assert [finding["code"] for finding in rejected if finding["code"] == "TID251"] == ["TID251"]

    target.write_text(
        textwrap.dedent(
            """\
            from compass_factory.ports.task_store import TaskStorePort

            STORE: TaskStorePort | None = None
            """
        ),
        encoding="utf-8",
    )
    corrected, allowed = _ruff(root, target)

    assert corrected.returncode == 0
    assert [finding for finding in allowed if finding["code"] == "TID251"] == []


def test_ports_adapters_and_tests_may_import_adapters(tmp_path: Path) -> None:
    root = _project_copy(tmp_path)
    port_user = _write(
        root,
        "src/compass_factory/core/port_user.py",
        """\
        from compass_factory.ports.task_store import TaskStorePort

        STORE: TaskStorePort | None = None
        """,
    )
    adapter_user = _write(
        root,
        "src/compass_factory/adapters/other.py",
        """\
        from compass_factory.adapters.sqlite_store import SqliteTaskStore

        STORE: SqliteTaskStore | None = None
        """,
    )
    test_user = _write(
        root,
        "tests/test_adapter_usage.py",
        """\
        from compass_factory.adapters.sqlite_store import SqliteTaskStore

        STORE: SqliteTaskStore | None = None
        """,
    )

    proc, findings = _ruff(root, port_user, adapter_user, test_user)

    assert proc.returncode == 0, findings
    assert findings == []


def test_existing_ruff_rules_remain_active_with_tid251_scoped(tmp_path: Path) -> None:
    root = _project_copy(tmp_path)
    core_style = _write(
        root,
        "src/compass_factory/core/style.py",
        """\
        import os
        """,
    )
    test_style = _write(
        root,
        "tests/test_style.py",
        """\
        import os
        """,
    )

    proc, findings = _ruff(root, core_style, test_style)

    assert proc.returncode == 1
    codes = {finding["code"] for finding in findings}
    assert "F401" in codes
    assert "TID251" not in codes
