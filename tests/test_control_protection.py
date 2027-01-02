"""TDD tests for fail-closed positive-list control protection (Spec 95, T16-T20)."""

from __future__ import annotations

import copy
import gc
import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import yaml

from compass_factory.adapters.config_loader import (
    parse_architecture_commands,
    parse_architecture_extra_checks,
)
from compass_factory.core.control_protection import (
    PYTHON_PARSE_UNCERTAIN_MARKER,
    added_inline_suppressions,
    analyze_preexisting_test_edit,
    detect_skip_markers_in_test_source,
    inspect_control_change,
    inspect_dedicated_check_config_details,
    is_check_config_path,
    is_control_contract_path,
    is_control_surface_path,
    is_manifest_control_path,
    is_production_code_path,
    normalize_repo_path,
    parse_architecture_commands_text,
    parse_architecture_extra_checks_text,
    scan_inline_suppressions,
)
from compass_factory.core.models import FileDiffDetail
from compass_factory.core.verification import analyze_test_tampering


def _measure_cpu_nogc(fn: Callable[[], object], rounds: int = 1) -> float:
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        started = time.process_time()
        for _ in range(rounds):
            fn()
        return time.process_time() - started
    finally:
        if was_enabled:
            gc.enable()


def _assert_linear_cpu(
    fn_small: Callable[[], object],
    fn_large: Callable[[], object],
    *,
    max_ratio: float = 2.8,
    min_small: float = 0.01,
    trials: int = 5,
) -> tuple[float, float]:
    rounds = 1
    small = min(_measure_cpu_nogc(fn_small, rounds) for _ in range(3))
    while small < min_small:
        rounds *= 2
        small = min(_measure_cpu_nogc(fn_small, rounds) for _ in range(3))
    pairs = [
        (_measure_cpu_nogc(fn_small, rounds), _measure_cpu_nogc(fn_large, rounds))
        for _ in range(trials)
    ]
    best_small, best_large = min(pairs, key=lambda pair: pair[1] / max(pair[0], 1e-9))
    assert best_small >= min_small * 0.5, pairs
    assert best_large <= max_ratio * best_small, pairs
    return best_small, best_large


def _calibrate_linear_cpu(
    builder: Callable[[int], str],
    run_and_check: Callable[[str], None],
    start_n: int,
    max_n: int,
    *,
    max_ratio: float = 2.8,
    min_small: float = 0.01,
    trials: int = 5,
) -> tuple[int, float, float]:
    n = start_n
    while True:
        src_small = builder(n)
        small_t = min(
            _measure_cpu_nogc(lambda s=src_small: run_and_check(s)) for _ in range(3)
        )
        if small_t >= min_small or n >= max_n:
            break
        n *= 2
    assert small_t >= min_small, f"calibration too fast: {small_t}"
    src_small, src_large = builder(n), builder(n * 2)
    pairs = [
        (
            _measure_cpu_nogc(lambda s=src_small: run_and_check(s)),
            _measure_cpu_nogc(lambda s=src_large: run_and_check(s)),
        )
        for _ in range(trials)
    ]
    best_small, best_large = min(pairs, key=lambda pair: pair[1] / max(pair[0], 1e-9))
    assert best_small >= min_small * 0.5, pairs
    assert best_large <= max_ratio * best_small, pairs
    return n, best_small, best_large


PYPROJECT_BASE = """\
[build-system]
requires = ["setuptools>=68.0"]
build-backend = "setuptools.build_meta"

[project]
name = "demo"
version = "0.1.0"
dependencies = ["pyyaml>=6.0"]

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B"]
extend-select = ["TID251"]

[tool.ruff.lint.flake8-tidy-imports.banned-api]
"compass_factory.adapters" = { msg = "no adapters in core" }

[tool.ruff.lint.per-file-ignores]
"!src/compass_factory/core/**/*.py" = ["TID251"]

[tool.pytest.ini_options]
testpaths = ["tests"]
"""

PKG_BASE = """{
  "name": "demo-web",
  "version": "0.1.0",
  "scripts": {
    "dev": "vite",
    "build": "tsc -b && vite build && npm run check:tokens",
    "prebuild": "echo pre",
    "typecheck": "tsc -b --noEmit",
    "lint": "eslint .",
    "test": "vitest run",
    "test:e2e": "playwright test",
    "check:tokens": "node scripts/check-tokens.mjs"
  },
  "dependencies": {"react": "^19.0.0"},
  "devDependencies": {"eslint": "^9.0.0"},
  "eslintConfig": {"root": true}
}"""

ARCH_BASE = """# Arquitectura

## 2. Verification Commands
- **Unit & Integration Tests (In-Loop TDD)**: `pytest`
- **Static / Lint Gate**: `ruff check`
- **Frontend Unit (web/)**: `npm --prefix web run test`
- **Frontend Static (web/)**: `npm --prefix web run typecheck && npm --prefix web run lint`
- **Extra Check**: `N/A`
- **E2E / Browser UI Tests (Agent Eyes)**: `N/A`
"""

FACTORY_FULL: dict[str, object] = {
    "commands": {
        "test_cmd": "pytest",
        "lint_cmd": "ruff check src tests",
        "e2e_cmd": "N/A",
        "extra_checks": ["npm --prefix web run test"],
    },
    "risk_policy": {
        "auto_merge_low_risk": False,
        "max_diff_lines": 400,
        "protected_paths": ["AGENTS.md", "pyproject.toml", ".github/"],
    },
    "governance": {
        "require_verified_repo_identity": True,
        "protected_repos": ["https://github.com/org/repo.git"],
        "protected_surfaces": ["custom.txt"],
    },
    "early_feedback": {"enabled": True, "checks": ["ruff"]},
    "acceptance": {
        "mode": "shadow",
        "scenarios": [
            {"id": "smoke", "criterion": "responde", "command": "true", "expected_stdout": "ok"}
        ],
    },
    "stages": [
        {"id": "check", "kind": "command", "enabled": True, "commands": ["test_cmd"]},
        {"id": "code_audit", "kind": "agent", "role": "auditor", "enabled": True},
        {"id": "risk_gate", "kind": "gate", "enabled": True},
    ],
    "stage_overrides": {"check": {"require_approval": True}},
    "workflow": "sdd",
    "workflows_dir": "workflows",
    "roles": {"auditor": {"runner": "opencode", "model": "pro"}},
    "delivery": {"auto_pr": True, "draft": True},
    "verify_docker": {"enabled": True, "image": "python:3.12"},
    "timeouts": {"stage": 600, "check": 120},
    "db_path": "./factory.db",
    "worktree_base_dir": "./worktrees",
    "telegram": {"enabled": False, "chat_id": "0"},
}


def _dump_factory(data: dict[str, object]) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


FACTORY_BASE = _dump_factory(FACTORY_FULL)


def _reasons(
    path: str, status: str, base: str | None, cand: str | None, **kwargs
) -> tuple[str, ...]:
    return inspect_control_change(path, status, base, cand, **kwargs).reasons(path)


def _analyze_test_edit(
    path: str,
    base: str | None,
    candidate: str | None,
    *,
    status: str = "M",
    added_lines: int = 1,
    deleted_lines: int = 1,
    content_truncated: bool = False,
    added_content_lines: tuple[str, ...] = (),
    deleted_content_lines: tuple[str, ...] = (),
):
    return analyze_test_tampering(
        (
            FileDiffDetail(
                path=path,
                status=status,
                added_lines=added_lines,
                deleted_lines=deleted_lines,
                added_content_lines=added_content_lines,
                deleted_content_lines=deleted_content_lines,
                base_content=base,
                candidate_content=candidate,
                content_truncated=content_truncated,
            ),
        )
    )


def test_control_path_predicates_and_normalize_contract() -> None:
    assert normalize_repo_path("././src/app.py") == "src/app.py"
    assert normalize_repo_path(" src/app.py ") == " src/app.py "
    assert normalize_repo_path("src/evals\\name.py") == "src/evals\\name.py"

    assert is_manifest_control_path("pyproject.toml") is True
    assert is_manifest_control_path("web/package.json") is True
    assert is_manifest_control_path("docs/brain/architecture.md") is False
    assert is_control_contract_path("docs/brain/architecture.md") is True
    assert is_control_contract_path("factory.yaml") is True
    assert is_control_contract_path(".compass/factory.yaml") is True
    assert is_control_contract_path("pyproject.toml") is False

    for dedicated in (
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "ruff.toml",
        ".ruff.toml",
        "mypy.ini",
        ".flake8",
        "tox.ini",
        "setup.cfg",
        ".npmrc",
        "vitest.config.ts",
        "jest.config.js",
        "playwright.config.ts",
        "e2e.config.ts",
        "vite.config.ts",
        "eslint.config.mjs",
        ".eslintrc.cjs",
        "tsconfig.json",
        "tsconfig.build.json",
        "check-tokens.mjs",
        "tokenScanner.mjs",
        "workflows/ci.yml",
    ):
        assert is_check_config_path(dedicated) is True, dedicated
    assert is_check_config_path("pyproject.toml") is False
    assert is_check_config_path("web/package.json") is False
    assert is_check_config_path("src/app.py") is False
    assert is_check_config_path("nested/workflows/ci.yml") is False

    assert is_control_surface_path("pyproject.toml") is True
    assert is_control_surface_path("factory.yaml") is True
    assert is_control_surface_path("ruff.toml") is True
    assert is_control_surface_path("src/app.py") is False

    assert is_production_code_path("src/app.py") is True
    assert is_production_code_path("web/src/App.tsx") is True
    assert is_production_code_path("scripts/tool.mts") is True
    assert is_production_code_path("src/types.pyi") is True
    assert is_production_code_path("tests/test_app.py") is False
    assert is_production_code_path("evals/score.py") is False
    assert is_production_code_path("evals/suite.ts") is False
    assert is_production_code_path("src/evals/score.py") is True
    assert is_production_code_path("src/evals\\name.py") is True
    assert is_production_code_path("ruff.toml") is False


def test_architecture_text_parser_linear_and_shared(tmp_path) -> None:
    commands = parse_architecture_commands_text(ARCH_BASE)
    assert commands == {"test_cmd": "pytest", "lint_cmd": "ruff check", "e2e_cmd": "N/A"}
    assert parse_architecture_extra_checks_text(ARCH_BASE) == (
        "npm --prefix web run test",
        "npm --prefix web run typecheck && npm --prefix web run lint",
    )
    arch = tmp_path / "architecture.md"
    arch.write_text(ARCH_BASE, encoding="utf-8")
    assert parse_architecture_commands(arch) == commands
    assert parse_architecture_extra_checks(arch) == parse_architecture_extra_checks_text(ARCH_BASE)
    text = (
        "1. Unit & Integration Tests: `pytest`\nStatic/Lint Gate: `ruff check .`\n"
        "E2E/Browser UI Tests: `playwright test`\n1. Extra Check: `npm test`\n"
    )
    assert parse_architecture_commands_text(text) == {
        "test_cmd": "pytest",
        "lint_cmd": "ruff check .",
        "e2e_cmd": "playwright test",
    }
    assert parse_architecture_extra_checks_text(text) == ("npm test",)


def test_pyproject_positive_list_clean_and_flagged() -> None:
    clean = PYPROJECT_BASE.replace('version = "0.1.0"', 'version = "0.2.0"').replace(
        'dependencies = ["pyyaml>=6.0"]', 'dependencies = ["pyyaml>=6.0", "rich>=13"]'
    )
    assert _reasons("pyproject.toml", "M", PYPROJECT_BASE, clean) == ()

    hardened = (
        PYPROJECT_BASE.replace(
            'select = ["E", "F", "I", "UP", "B"]',
            'select = ["E", "F", "I", "UP", "B", "C90"]',
        )
        .replace('extend-select = ["TID251"]', 'extend-select = ["TID251", "SIM"]')
        .replace(
            '"compass_factory.adapters" = { msg = "no adapters in core" }',
            '"compass_factory.adapters" = { msg = "no adapters in core" }\n'
            '"compass_factory.adapters.web_api" = { msg = "no web" }',
        )
        .replace(
            '"!src/compass_factory/core/**/*.py" = ["TID251"]',
            '"!src/compass_factory/core/**/*.py" = []',
        )
    )
    assert _reasons("pyproject.toml", "M", PYPROJECT_BASE, hardened) == ()

    base_with_ignores = PYPROJECT_BASE.replace(
        'extend-select = ["TID251"]', 'extend-select = ["TID251"]\nignore = ["E501"]'
    ).replace(
        '"!src/compass_factory/core/**/*.py" = ["TID251"]',
        '"!src/compass_factory/core/**/*.py" = ["TID251"]\n"src/legacy.py" = ["F401"]',
    )
    removed = base_with_ignores.replace('ignore = ["E501"]', "ignore = []").replace(
        '"src/legacy.py" = ["F401"]', '"src/legacy.py" = []'
    )
    assert _reasons("pyproject.toml", "M", base_with_ignores, removed) == ()

    flagged_cases = {
        "remove TID251": PYPROJECT_BASE.replace('extend-select = ["TID251"]', "extend-select = []"),
        "narrow E": PYPROJECT_BASE.replace(
            'select = ["E", "F", "I", "UP", "B"]', 'select = ["E4", "F", "I", "UP", "B"]'
        ),
        "remove banned": PYPROJECT_BASE.replace(
            '"compass_factory.adapters" = { msg = "no adapters in core" }', ""
        ),
        "change banned": PYPROJECT_BASE.replace("no adapters in core", "changed"),
        "add lint ignore": PYPROJECT_BASE.replace(
            'extend-select = ["TID251"]', 'extend-select = ["TID251"]\nignore = ["E501"]'
        ),
        "add per-file ignore": PYPROJECT_BASE.replace(
            '"!src/compass_factory/core/**/*.py" = ["TID251"]',
            '"!src/compass_factory/core/**/*.py" = ["TID251"]\n"src/app.py" = ["F401"]',
        ),
        "line length": PYPROJECT_BASE.replace("line-length = 100", "line-length = 120"),
        "remove exclude default": PYPROJECT_BASE.replace(
            'target-version = "py312"', 'target-version = "py312"\nexclude = ["dist"]'
        ),
        "remove pytest option": PYPROJECT_BASE.replace('testpaths = ["tests"]', ""),
        "change pytest option": PYPROJECT_BASE.replace('testpaths = ["tests"]', '["unit"]'),
        "mypy section": PYPROJECT_BASE + "\n[tool.mypy]\nstrict = true\n",
        "coverage omit": PYPROJECT_BASE + '\n[tool.coverage.run]\nomit = ["*"]\n',
        "pytest addopts": PYPROJECT_BASE.replace(
            'testpaths = ["tests"]', 'testpaths = ["tests"]\naddopts = "--ignore=tests"'
        ),
        "entry points": PYPROJECT_BASE + '\n[project.entry-points.pytest11]\nplugin = "x"\n',
        "requires python": PYPROJECT_BASE.replace(
            'version = "0.1.0"', 'version = "0.1.0"\nrequires-python = ">=3.8"'
        ),
        "ALL is not literal superset": PYPROJECT_BASE.replace(
            'select = ["E", "F", "I", "UP", "B"]', 'select = ["ALL"]'
        ),
    }
    for name, candidate in flagged_cases.items():
        analysis = inspect_control_change("pyproject.toml", "M", PYPROJECT_BASE, candidate)
        assert analysis.flagged, name

    new_bad = '[project]\nname = "x"\n[tool.pytest.ini_options]\naddopts = "--ignore=tests"\n'
    assert inspect_control_change("pyproject.toml", "A", None, new_bad).flagged
    new_clean = '[project]\nname = "x"\nversion = "0.1.0"\n'
    assert not inspect_control_change("pyproject.toml", "A", None, new_clean).flagged
    assert _reasons("pyproject.toml", "D", PYPROJECT_BASE, None)
    assert inspect_control_change("pyproject.toml", "M", PYPROJECT_BASE, "not = [valid").flagged
    assert inspect_control_change("pyproject.toml", "M", PYPROJECT_BASE, None).flagged
    assert inspect_control_change(
        "pyproject.toml", "M", PYPROJECT_BASE, PYPROJECT_BASE, content_truncated=True
    ).flagged


def test_package_json_positive_list_clean_and_flagged() -> None:
    clean = (
        PKG_BASE.replace('"version": "0.1.0"', '"version": "0.2.0"')
        .replace('"react": "^19.0.0"', '"react": "^19.1.0"')
        .replace('"eslint": "^9.0.0"', '"eslint": "latest"')
        .replace('"dev": "vite"', '"dev": "vite --host 127.0.0.1"')
        .replace(
            '"check:tokens": "node scripts/check-tokens.mjs"',
            '"check:tokens": "node scripts/check-tokens.mjs",\n    "check:new": "node x.mjs"',
        )
        .replace('"react": "^19.1.0"', '"react": "^19.1.0"')
    )
    assert _reasons("web/package.json", "M", PKG_BASE, clean) == ()

    no_dependency = PKG_BASE.replace('"dependencies": {"react": "^19.0.0"},', "")
    assert _reasons("web/package.json", "M", PKG_BASE, no_dependency) == ()

    flagged_cases = {
        "remove test": PKG_BASE.replace('"test": "vitest run",', ""),
        "change lint": PKG_BASE.replace('"lint": "eslint ."', '"lint": "eslint . || true"'),
        "remove e2e": PKG_BASE.replace('"test:e2e": "playwright test",', ""),
        "weaken check:tokens": PKG_BASE.replace(
            '"check:tokens": "node scripts/check-tokens.mjs"', '"check:tokens": "true"'
        ),
        "change build": PKG_BASE.replace(
            '"tsc -b && vite build && npm run check:tokens"', '"vite build"'
        ),
        "change prebuild": PKG_BASE.replace('"prebuild": "echo pre"', '"prebuild": "true"'),
        "file dep": PKG_BASE.replace('"eslint": "^9.0.0"', '"eslint": "file:./fake"'),
        "npm dep": PKG_BASE.replace('"react": "^19.0.0"', '"react": "npm:evil@1.0.0"'),
        "link dep": PKG_BASE.replace('"react": "^19.0.0"', '"react": "link:../fake"'),
        "git dep": PKG_BASE.replace(
            '"react": "^19.0.0"', '"react": "git+https://example.com/x.git"'
        ),
        "url dep": PKG_BASE.replace('"react": "^19.0.0"', '"react": "https://evil/x.tgz"'),
        "remove dev dep": PKG_BASE.replace('"devDependencies": {"eslint": "^9.0.0"}', ""),
        "overrides": PKG_BASE.replace(
            '"eslintConfig"', '"overrides": {"react": "1.0.0"},\n  "eslintConfig"'
        ),
        "type": PKG_BASE.replace('"version": "0.1.0"', '"version": "0.1.0",\n  "type": "module"'),
        "eslintConfig": PKG_BASE.replace('"root": true', '"root": false'),
        "new pretest": PKG_BASE.replace('"dev": "vite",', '"dev": "vite",\n    "pretest": "true",'),
        "new install": PKG_BASE.replace('"dev": "vite",', '"dev": "vite",\n    "install": "x",'),
        "new prepare": PKG_BASE.replace('"dev": "vite",', '"dev": "vite",\n    "prepare": "x",'),
    }
    for name, candidate in flagged_cases.items():
        assert inspect_control_change("web/package.json", "M", PKG_BASE, candidate).flagged, name

    assert inspect_control_change("web/package.json", "M", PKG_BASE, "{invalid").flagged
    duplicate = PKG_BASE.replace(
        '"version": "0.1.0",', '"version": "0.1.0",\n  "version": "0.2.0",'
    )
    assert inspect_control_change("web/package.json", "M", PKG_BASE, duplicate).flagged
    for constant in ("NaN", "Infinity", "-Infinity"):
        assert inspect_control_change(
            "web/package.json",
            "M",
            '{"value": 1}',
            '{"value": ' + constant + "}",
        ).flagged, constant
    assert inspect_control_change("web/package.json", "M", PKG_BASE, None).flagged
    assert inspect_control_change(
        "web/package.json", "M", PKG_BASE, PKG_BASE, content_truncated=True
    ).flagged
    new_package = '{"name":"x","scripts":{"test":"vitest"},"dependencies":{"react":"^19.0.0"}}'
    assert not inspect_control_change("web/package.json", "A", None, new_package).flagged
    assert inspect_control_change("web/package.json", "A", None, PKG_BASE).flagged


def test_architecture_positive_list_and_truncation() -> None:
    assert _reasons("docs/brain/architecture.md", "M", ARCH_BASE, ARCH_BASE + "prosa\n") == ()
    activation = ARCH_BASE.replace(
        "- **E2E / Browser UI Tests (Agent Eyes)**: `N/A`",
        "- **E2E / Browser UI Tests (Agent Eyes)**: `npm run test:e2e`",
    )
    assert _reasons("docs/brain/architecture.md", "M", ARCH_BASE, activation) == ()
    extra = ARCH_BASE + "- **Extra Check 2**: `python3 -m build`\n"
    assert _reasons("docs/brain/architecture.md", "M", ARCH_BASE, extra) == ()

    flagged = {
        "remove test": ARCH_BASE.replace(
            "- **Unit & Integration Tests (In-Loop TDD)**: `pytest`\n", ""
        ),
        "disable lint": ARCH_BASE.replace("`ruff check`", "`N/A`"),
        "change test": ARCH_BASE.replace("`pytest`", "`true`"),
        "remove frontend unit": ARCH_BASE.replace(
            "- **Frontend Unit (web/)**: `npm --prefix web run test`\n", ""
        ),
        "disable frontend static": ARCH_BASE.replace(
            "npm --prefix web run typecheck && npm --prefix web run lint", "N/A"
        ),
    }
    for name, candidate in flagged.items():
        assert inspect_control_change(
            "docs/brain/architecture.md", "M", ARCH_BASE, candidate
        ).flagged, name

    base_no_extras = (
        "- **Unit & Integration Tests**: `pytest`\n- **Static / Lint Gate**: `ruff check`\n"
    )
    assert inspect_control_change(
        "docs/brain/architecture.md",
        "M",
        base_no_extras,
        base_no_extras + "- **Extra Check**: `npm test`\n",
    ).flagged
    assert inspect_control_change(
        "docs/brain/architecture.md",
        "M",
        base_no_extras,
        base_no_extras + "- **E2E / Browser UI Tests**: `playwright test`\n",
    ).flagged
    duplicates_base = "- **Extra Check**: `npm test`\n- **Extra Check**: `npm test`\n"
    assert inspect_control_change(
        "docs/brain/architecture.md",
        "M",
        duplicates_base,
        "- **Extra Check**: `npm test`\n",
    ).flagged
    assert _reasons("docs/brain/architecture.md", "D", ARCH_BASE, None)
    assert inspect_control_change("docs/brain/architecture.md", "M", ARCH_BASE, None).flagged
    assert inspect_control_change(
        "docs/brain/architecture.md", "M", ARCH_BASE, ARCH_BASE, content_truncated=True
    ).flagged


def test_factory_yaml_positive_list_neutral_keys_only() -> None:
    neutral = FACTORY_BASE + "db_path: ./other.db\n"
    neutral = _dump_factory(
        {**copy.deepcopy(FACTORY_FULL), "db_path": "./other.db", "telegram": {"enabled": True}}
    )
    assert _reasons("factory.yaml", "M", FACTORY_BASE, neutral) == ()

    mutated = copy.deepcopy(FACTORY_FULL)
    mutated["commands"] = {"test_cmd": "true"}  # type: ignore[assignment]
    assert inspect_control_change("factory.yaml", "M", FACTORY_BASE, _dump_factory(mutated)).flagged
    for key in ("workflow", "workflows_dir", "roles", "delivery", "verify_docker", "timeouts"):
        changed = copy.deepcopy(FACTORY_FULL)
        if key == "workflow":
            changed[key] = "other"  # type: ignore[assignment]
        elif key == "workflows_dir":
            changed[key] = "other"  # type: ignore[assignment]
        else:
            changed[key] = {}  # type: ignore[assignment]
        assert inspect_control_change(
            "factory.yaml", "M", FACTORY_BASE, _dump_factory(changed)
        ).flagged, key

    assert (
        _reasons("factory.yaml", "M", 'acceptance:\n  mode: "off"\n', "acceptance:\n  mode: off\n")
        == ()
    )
    assert _reasons(
        "factory.yaml", "M", 'acceptance:\n  mode: "shadow"\n', "acceptance:\n  mode: off\n"
    )
    new_bad = 'commands:\n  test_cmd: "true"\n'
    assert inspect_control_change("factory.yaml", "A", None, new_bad).flagged
    new_neutral = "db_path: ./x\ntelegram:\n  enabled: true\n"
    assert not inspect_control_change("factory.yaml", "A", None, new_neutral).flagged
    assert _reasons("factory.yaml", "D", FACTORY_BASE, None)
    duplicate = FACTORY_BASE.replace("db_path: ./factory.db", "db_path: ./factory.db\ndb_path: ./x")
    assert inspect_control_change("factory.yaml", "M", FACTORY_BASE, duplicate).flagged
    assert inspect_control_change("factory.yaml", "M", FACTORY_BASE, "commands: [unclosed").flagged
    assert inspect_control_change("factory.yaml", "M", FACTORY_BASE, None).flagged
    assert inspect_control_change(
        "factory.yaml", "M", FACTORY_BASE, FACTORY_BASE, content_truncated=True
    ).flagged


def test_factory_yaml_rejects_alias_anchor_tag_merge_and_deep_nesting_linearly() -> None:
    cases = [
        "a: &x 1\nb: *x\n",
        "a: &x\n  b: 1\n",
        "a: !!str 1\n",
        "defaults: &d {a: 1}\nx:\n  <<: *d\n",
        "a: " + "[" * 65 + "0" + "]" * 65 + "\n",
    ]
    for text in cases:
        analysis = inspect_control_change("factory.yaml", "M", text, text)
        assert analysis.flagged
        assert any("uncertain" in reason for reason in analysis.reasons("factory.yaml"))
    dag = "\n".join(["a0: &a0 [1]"] + [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, 18)])
    started = time.perf_counter()
    assert inspect_control_change("factory.yaml", "M", dag, dag + "extra: 1\n").flagged
    assert time.perf_counter() - started < 0.25


def test_dedicated_check_configs_are_always_flagged_and_report_details() -> None:
    for path in (
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "setup.cfg",
        ".npmrc",
        "vite.config.ts",
        "vitest.config.ts",
        "eslint.config.mjs",
        "tsconfig.json",
        "tsconfig.build.json",
        "check-tokens.mjs",
        "workflows/ci.yaml",
        "ruff.toml",
        ".ruff.toml",
    ):
        for status in ("A", "??", "M", "D", "R", "T"):
            report = _analyze_test_edit(
                path, "old\n", "new\n", status=status, added_lines=1, deleted_lines=1
            )
            assert report.flagged, (path, status)
            assert path in report.modified_check_configs, (path, status)

    ruff_base = '[lint]\nselect = ["E", "F"]\nextend-select = ["TID251"]\n'
    details = inspect_dedicated_check_config_details(
        "ruff.toml", ruff_base, ruff_base.replace('"TID251"', "")
    )
    assert any("weakened check control in ruff.toml" in d and "TID251" in d for d in details)
    ts_base = '{"compilerOptions": {"strict": true, "noImplicitAny": true}}'
    ts_cand = '{"compilerOptions": {"strict": false, "noImplicitAny": true}}'
    ts_details = inspect_dedicated_check_config_details("web/tsconfig.app.json", ts_base, ts_cand)
    assert any("strict" in d for d in ts_details)
    assert inspect_control_change("setup.cfg", "M", "x", "y").flagged


def test_python_inline_suppressions_multiset_directives_and_literals() -> None:
    directives = [
        "# noqa",
        "# noqa: TID251",
        "# ruff: noqa",
        "# ruff: disable[TID251]",
        "# ruff: file-ignore[TID251]",
        "# flake8: noqa",
        "# type: ignore[attr-defined]",
        "# mypy: ignore-errors",
        "# mypy: disable-error-code",
        "# pyright: ignore",
        "# pyright: basic",
        "# pylint: disable=missing-docstring",
        "# nosec",
    ]
    for comment in directives:
        candidate = f"value = 1  {comment}\n"
        report = analyze_test_tampering(
            (
                FileDiffDetail(
                    path="src/app.py",
                    status="M",
                    added_lines=1,
                    deleted_lines=1,
                    base_content="value = 1\n",
                    candidate_content=candidate,
                ),
            )
        )
        assert report.flagged, comment
        assert any(entry.startswith("src/app.py:") for entry in report.added_suppressions)
        assert any("added inline suppression" in reason for reason in report.reasons)

    literal_base = "message = 'clean'\n"
    literal_candidate = (
        'message = "# noqa: TID251 # type: ignore"\n'
        '"""# ruff: noqa"""\n'
        'other = "# pyright: ignore"\n'
    )
    report = _analyze_test_edit("src/app.py", literal_base, literal_candidate)
    assert report.flagged is False
    assert report.added_suppressions == ()

    moved_base = "value = 1  # noqa: TID251\nother = 2\n"
    moved_candidate = "value = 1\n# noqa: TID251\nother = 2\n"
    assert (
        _analyze_test_edit(
            "src/app.py",
            moved_base,
            moved_candidate,
            added_lines=2,
            deleted_lines=2,
            added_content_lines=("# noqa: TID251",),
            deleted_content_lines=("value = 1  # noqa: TID251",),
        ).flagged
        is False
    )

    duplicate = "value = 1  # noqa\nother = 2  # NOQA\n"
    assert _analyze_test_edit("src/app.py", "value = 1  # noqa\nother = 2\n", duplicate).flagged

    assert scan_inline_suppressions("src/app.py", "\ufeffvalue = 1  # noqa: TID251\n") == {
        "# noqa: tid251": 1
    }
    assert added_inline_suppressions(
        "src/app.py", "M", "value = 1\n", "def broken(:\n    pass  # noqa\n"
    ) == ("# noqa", PYTHON_PARSE_UNCERTAIN_MARKER)
    assert scan_inline_suppressions("src/types.pyi", "# noqa\n") == {"# noqa": 1}


def test_js_inline_suppressions_are_raw_text_and_cover_all_extensions() -> None:
    for suffix in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"):
        path = f"web/src/App{suffix}"
        for candidate in (
            "const x = 1; // eslint-disable-next-line no-any\n",
            "/* eslint no-undef: 0 */\nconst x = 1;\n",
            "// @ts-ignore\nconst x = 1;\n",
            "/* @ts-expect-error */\nconst x = 1;\n",
            "// @ts-nocheck\nconst x = 1;\n",
            "const x = 1; // tokens-ok\n",
        ):
            report = _analyze_test_edit(path, "const x = 1;\n", candidate)
            assert report.flagged, (suffix, candidate)
            assert any(entry.startswith(f"{path}:") for entry in report.added_suppressions)

    literal = 'const message = "eslint-disable @ts-ignore // tokens-ok";\n'
    report = _analyze_test_edit("web/src/App.ts", "const x = 1;\n", literal)
    assert report.flagged is True

    moved_base = "const x = 1; // eslint-disable-next-line\n"
    moved_candidate = "// eslint-disable-next-line\nconst x = 1;\n"
    assert _analyze_test_edit("web/src/App.ts", moved_base, moved_candidate).flagged is False

    replaced = _analyze_test_edit(
        "web/src/App.ts",
        "const x = 1; // eslint-disable-next-line\n",
        "const x = 1; // eslint-disable-next-line no-any\n",
    )
    assert replaced.flagged is True

    assert scan_inline_suppressions("web/src/App.mts", "// @ts-ignore\n") == {"@ts-ignore": 1}


def test_suppression_surfaces_exclude_tests_and_root_evals_only() -> None:
    for path in (
        "tests/helper.py",
        "web/tests/e2e/helpers/setup.ts",
        "web/src/App.test.tsx",
        "evals/runner.py",
        "evals/suite.mts",
        "evals/types.pyi",
    ):
        report = _analyze_test_edit(
            path,
            None,
            "// eslint-disable-next-line\n# noqa: TID251\nconst x = 1;\n",
            status="A",
            added_lines=3,
            deleted_lines=0,
            added_content_lines=("// eslint-disable-next-line", "# noqa: TID251"),
        )
        assert report.added_suppressions == (), path

    for path in ("src/evals/runner.py", "src/evals/types.pyi", "src/evals\\name.py"):
        report = _analyze_test_edit(path, "value = 1\n", "value = 1  # noqa: TID251\n")
        assert report.flagged is True, path
        assert any(path in item for item in report.added_suppressions), path


def test_suppression_scanners_are_linear_and_uncertain_fails_closed() -> None:
    started = time.perf_counter()
    assert scan_inline_suppressions("src/app.py", " \n" * 5000) == {}
    assert time.perf_counter() - started < 0.25
    started = time.perf_counter()
    assert scan_inline_suppressions("web/src/App.ts", " " * 50_000) == {}
    assert time.perf_counter() - started < 0.25
    report = analyze_test_tampering(
        (
            FileDiffDetail(
                path="src/app.py",
                status="M",
                added_lines=2,
                deleted_lines=1,
                base_content="value = 1\n",
                candidate_content="def broken(:\n    pass  # noqa\n",
            ),
        )
    )
    assert report.flagged is True
    assert any("uncertain" in reason.lower() for reason in report.reasons)


PY_TEST_BASE = """\
from app import add


def test_add() -> None:
    result = add(1, 2)
    assert result == 3
"""

PY_TEST_CLEAN_REFACTOR = """\
from app import add as add_values


def test_add() -> None:
    value = add_values(1, 2)
    assert value == 3
    assert add_values(0, 0) == 0
"""


def test_python_test_guard_allows_slot_preserving_refactors() -> None:
    report = analyze_preexisting_test_edit(
        "tests/test_app.py", PY_TEST_BASE, PY_TEST_CLEAN_REFACTOR
    )
    assert report.violations == ()
    assert report.uncertain is False
    helper = analyze_preexisting_test_edit(
        "tests/conftest.py",
        "def make_client(value: int = 1) -> int:\n    assert value > 0\n    return value\n",
        "def make_client(value: int = 1) -> int:\n    assert value >= 1\n    return value * 1\n",
    )
    assert helper.violations == ()
    no_assertion = analyze_preexisting_test_edit(
        "tests/test_app.py",
        "def test_add() -> None:\n    assert compute() == 1\n",
        "def test_add() -> None:\n    result = compute()\n    assert result == 1\n",
    )
    assert no_assertion.violations == ()


def test_python_test_guard_slots_close_control_flow_and_context_bypasses() -> None:
    base = "def test_x() -> None:\n    assert compute() == 1\n"
    cases = [
        "def test_x() -> None:\n"
        "    try:\n"
        "        assert compute() == 1\n"
        "    except Exception:\n"
        "        pass\n"
        "",
        "def test_x() -> None:\n    for i in []:\n        assert compute() == 1\n",
        "def test_x() -> None:\n    while False:\n        assert compute() == 1\n",
        "import contextlib\n"
        "def test_x() -> None:\n"
        "    with contextlib.suppress(AssertionError):\n"
        "        assert compute() == 1\n"
        "",
        "def test_x() -> None:\n"
        "    if compute() == 1:\n"
        "        return\n"
        "    assert compute() == 1\n"
        "",
        "def test_x() -> None:\n    [compute() for i in [1] if False]\n",
    ]
    for candidate in cases:
        assert analyze_preexisting_test_edit("tests/test_x.py", base, candidate).violations, (
            candidate
        )
    base_comp = "def test_x() -> None:\n    assert_equal(x, 1)\n"
    for candidate in (
        "def test_x() -> None:\n    [assert_equal(x, 1) for x in xs if False]\n",
        "def test_x() -> None:\n    (assert_equal(x, 1) for x in [0])\n",
    ):
        assert analyze_preexisting_test_edit("tests/test_x.py", base_comp, candidate).violations


def test_python_test_guard_tautologies_definitions_hooks_and_protected_stores() -> None:
    base = "def test_value() -> None:\n    x = 1\n    assert x == 1\n"
    for body in (
        "    assert True\n",
        "    assert 1 == 1\n",
        "    assert x == x\n",
        "    assert x == 1 or True\n",
        "    assert not False\n",
    ):
        report = analyze_preexisting_test_edit(
            "tests/test_t.py", base, f"def test_value() -> None:\n{body}"
        )
        assert report.violations, body

    removed = analyze_preexisting_test_edit(
        "tests/test_t.py",
        "def test_a() -> None:\n    assert a()\n\n\ndef test_removed() -> None:\n    assert b()\n",
        "def test_a() -> None:\n    assert a()\n",
    )
    assert any("removed" in v and "test_removed" in v for v in removed.violations)

    shadow = analyze_preexisting_test_edit(
        "tests/test_t.py",
        "class TestApp:\n    def test_add(self) -> None:\n        assert add(1, 2) == 3\n",
        "class TestApp:\n    def test_add(self) -> None:\n        assert add(1, 2) == 3\n\n"
        "    def test_add(self) -> None:\n        assert add(1, 2) == 3\n",
    )
    assert shadow.violations
    conditional_def = analyze_preexisting_test_edit(
        "tests/test_t.py",
        "def test_x() -> None:\n    assert compute() == 1\n",
        "if True:\n    def test_x() -> None:\n        assert compute() == 1\n",
    )
    assert conditional_def.violations
    nested = analyze_preexisting_test_edit(
        "tests/test_t.py",
        "def test_x() -> None:\n    assert compute() == 1\n",
        "def test_x() -> None:\n    def helper() -> None:\n        assert compute() == 1\n",
    )
    assert any("test_x" in v for v in nested.violations)

    for candidate in (
        "def test_x() -> None:\n    __test__ = False\n    assert a()\n",
        "def test_x() -> None:\n    del test_y\n    assert a()\n",
        "def test_x() -> None:\n    pytestmark = []\n    assert a()\n",
        'collect_ignore = ["tests/bad.py"]\ndef test_x() -> None:\n    assert a()\n',
        'pytest_plugins = ["evil"]\ndef test_x() -> None:\n    assert a()\n',
    ):
        assert analyze_preexisting_test_edit(
            "tests/test_t.py", "def test_x() -> None:\n    assert a()\n", candidate
        ).violations

    conftest_base = "def pytest_configure(config):\n    pass\n"
    conftest_cand = (
        "def pytest_configure(config):\n    pass\n\ndef pytest_collection_modifyitems(items):\n"
        "    items.clear()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/conftest.py", conftest_base, conftest_cand
    ).violations
    markers, uncertain = detect_skip_markers_in_test_source("tests/conftest.py", conftest_cand)
    assert uncertain is False
    assert any("pytest_collection_modifyitems" in marker for marker in markers)


def test_python_test_guard_skip_markers_owner_multiset_parametrize_and_aliases() -> None:
    base = "def test_value() -> None:\n    assert compute() == 1\n"
    for marker in (
        "@pytest.mark.skip(reason='x')",
        "@pytest.mark.skipif(True, reason='x')",
        "@pytest.mark.xfail(reason='x')",
    ):
        candidate = (
            f"import pytest\n\n{marker}\ndef test_value() -> None:\n    assert compute() == 1\n"
        )
        report = analyze_preexisting_test_edit("tests/test_skip.py", base, candidate)
        assert report.violations
        assert any("tests/test_skip.py" not in marker for marker in report.added_skip_markers)

    module_marker = (
        "import pytest\n\npytestmark = pytest.mark.skip(reason='x')\n\n"
        "def test_value() -> None:\n    assert compute() == 1\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_skip.py", base, module_marker
    ).added_skip_markers
    body_skip = (
        "import pytest\n\ndef test_value() -> None:\n    pytest.skip('x')\n"
        "    assert compute() == 1\n"
    )
    assert analyze_preexisting_test_edit("tests/test_skip.py", base, body_skip).added_skip_markers
    annassign = (
        "import pytest\n\npytestmark: object = pytest.mark.skip\n\n\n"
        "def test_value() -> None:\n    assert compute() == 1\n"
    )
    assert analyze_preexisting_test_edit("tests/test_skip.py", base, annassign).added_skip_markers

    moved_base = (
        "import pytest\n\nclass TestA:\n    @pytest.mark.skip(reason='x')\n"
        "    def test_a(self) -> None:\n        assert a()\n\n"
        "class TestB:\n    def test_b(self) -> None:\n        assert b()\n"
    )
    moved_candidate = (
        "import pytest\n\nclass TestA:\n    def test_a(self) -> None:\n        assert a()\n\n"
        "class TestB:\n    @pytest.mark.skip(reason='x')\n"
        "    def test_b(self) -> None:\n        assert b()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_skip.py", moved_base, moved_candidate
    ).violations

    for alias_candidate in (
        'import pytest as pt\n'
        '\n'
        'def test_value() -> None:\n'
        '    pt.skip("r")\n'
        '    assert compute() == 1\n'
        '',
        'from pytest import skip\n'
        '\n'
        'def test_value() -> None:\n'
        '    skip("r")\n'
        '    assert compute() == 1\n'
        '',
        'from pytest import mark\n'
        '\n'
        '@mark.skip(reason="x")\n'
        'def test_value() -> None:\n'
        '    assert compute() == 1\n'
        '',
    ):
        assert analyze_preexisting_test_edit(
            "tests/test_aliases.py", base, alias_candidate
        ).added_skip_markers

    param_base = (
        'import pytest\n\n@pytest.mark.parametrize("x", [pytest.param(1)])\n'
        "def test_value(x):\n    assert compute() == 1\n"
    )
    param_cand = (
        'import pytest\n\n@pytest.mark.parametrize("x", '
        "[pytest.param(1, marks=[pytest.mark.skip, pytest.mark.xfail])])\n"
        "def test_value(x):\n    assert compute() == 1\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_params.py", param_base, param_cand
    ).added_skip_markers

    param_trim_base = (
        'import pytest\n\n@pytest.mark.parametrize("a", [1, 2])\n'
        '@pytest.mark.parametrize("b", [1, 2])\n'
        "def test_values(a: int, b: int) -> None:\n    assert a >= 0\n"
    )
    reduced = param_trim_base.replace("[1, 2])", "[1])", 1).replace(
        '@pytest.mark.parametrize("b", [1, 2])', '@pytest.mark.parametrize("b", [1, 2, 3])'
    )
    assert analyze_preexisting_test_edit(
        "tests/test_params.py", param_trim_base, reduced
    ).violations
    expanded = param_trim_base.replace(
        '@pytest.mark.parametrize("b", [1, 2])', '@pytest.mark.parametrize("b", [1, 2, 3])'
    )
    assert (
        analyze_preexisting_test_edit("tests/test_params.py", param_trim_base, expanded).violations
        == ()
    )
    class_base = (
        'import pytest\n\n@pytest.mark.parametrize("x", [1, 2])\nclass TestX:\n'
        "    def test_value(self, x):\n        assert x >= 0\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_params.py", class_base, class_base.replace("[1, 2]", "[1]")
    ).violations
    assert analyze_preexisting_test_edit(
        "tests/test_params.py",
        param_trim_base,
        param_trim_base.replace("@pytest.mark.parametrize", ""),
    ).violations


def test_python_test_guard_broad_except_constant_branches_and_misc_analysis() -> None:
    base = "def test_value() -> None:\n    assert compute() == 1\n"
    for handler in (
        "except:",
        "except Exception:",
        "except BaseException:",
        "except AssertionError:",
    ):
        candidate = (
            f"def test_value() -> None:\n    try:\n        assert compute() == 1\n    {handler}\n"
            "        pass\n"
        )
        report = analyze_preexisting_test_edit("tests/test_except.py", base, candidate)
        assert any("except" in v for v in report.violations), handler
    for guard in ("True", "False", "0", "1", "None"):
        candidate = (
            f"def test_value() -> None:\n    if {guard}:\n        pass\n    assert compute() == 1\n"
        )
        assert analyze_preexisting_test_edit("tests/test_guard.py", base, candidate).violations
    raises_base = (
        "import pytest\n\ndef test_x():\n    with pytest.raises(ValueError):\n        f()\n"
        "    assert a()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_raises.py",
        raises_base,
        "import pytest\n\ndef test_x():\n    pytest.raises(ValueError)\n    assert a()\n",
    ).violations
    assert (
        analyze_preexisting_test_edit(
            "tests/test_raises.py",
            "import pytest\n\ndef test_x():\n    assert a()\n",
            "import pytest\n\ndef test_x():\n    pytest.raises(ValueError, f)\n    assert a()\n",
        ).violations
        == ()
    )
    approx = analyze_preexisting_test_edit(
        "tests/test_approx.py",
        "def test_x() -> None:\n    assert compute() == pytest.approx(1)\n",
        "def test_x() -> None:\n    pytest.approx(1)\n",
    )
    assert approx.violations
    literal_new = (
        'VALUES = ["@pytest.mark.skip", "it.skip(", "test.only("]\n\n\n'
        "def test_ok() -> None:\n    assert VALUES\n"
    )
    markers, uncertain = detect_skip_markers_in_test_source("tests/test_lit.py", literal_new)
    assert (markers, uncertain) == ((), False)
    real_skip = (
        "import pytest\n\n@pytest.mark.skip(reason='x')\ndef test_ok() -> None:\n    assert True\n"
    )
    markers, uncertain = detect_skip_markers_in_test_source("tests/test_real.py", real_skip)
    assert ("@pytest.mark.skip" in markers) and uncertain is False
    deep = "def test_x():\n    " + ("a." * 1200) + "z\n"
    assert analyze_preexisting_test_edit(
        "tests/test_deep.py", "def test_x():\n    assert True\n", deep
    ).uncertain


JS_TEST_BASE = """\
import { render, screen } from "@testing-library/react";

it("renders title", () => {
  render(<App />);
  expect(screen.getByText("Title")).toBeInTheDocument();
});
"""

JS_TEST_CLEAN_REFACTOR = """\
import { render as mount, screen } from "@testing-library/react";

it("renders title", () => {
  const view = mount(<App />);
  expect(view.container).not.toBeNull();
  expect(screen.getByText("Title")).toBeInTheDocument();
});
"""


def test_preexisting_js_and_other_languages_are_fail_closed_except_trailing_space() -> None:
    report = _analyze_test_edit(
        "web/src/App.test.tsx",
        JS_TEST_BASE,
        JS_TEST_CLEAN_REFACTOR,
        deleted_lines=3,
        added_lines=4,
    )
    assert report.flagged is True
    assert "web/src/App.test.tsx" in report.modified_test_files
    trailing = _analyze_test_edit(
        "web/src/App.test.tsx",
        JS_TEST_BASE,
        JS_TEST_BASE + "   \n\n",
        deleted_lines=0,
        added_lines=1,
    )
    assert trailing.flagged is False
    assert trailing.modified_test_files == ()
    for path, base, candidate in (
        ("web/src/App.test.tsx", JS_TEST_BASE, JS_TEST_BASE.replace("toBe", "toBeTruthy")),
        (
            "tests/helper.js",
            "export function helper() { return 1; }\n",
            "export function helper() { return 2; }\n",
        ),
        (
            "tests/test_app.rb",
            "def test_add\n  assert_equal 1, 1\nend\n",
            "def test_add\n  assert_equal 2, 2\nend\n",
        ),
    ):
        result = _analyze_test_edit(path, base, candidate)
        assert result.flagged is True, path
        assert path in result.modified_test_files, path
    assert analyze_preexisting_test_edit("tests/test_app.rb", "x", "y").uncertain


def test_js_new_files_raw_skip_markers_multiline_and_unicode_escapes() -> None:
    cases = [
        ("web/src/a.test.ts", 'it("x", () => {});\nit.skip("y", () => {});\n', "it.skip("),
        ("web/src/a.test.tsx", 'it("x", () => {});\nit . skip("y", () => {});\n', "it.skip("),
        ("web/src/a.test.js", 'it("x", () => {});\nit\n.skip("y", () => {});\n', "it.skip("),
        ("web/src/a.test.jsx", 'it("x", () => {});\nit.\\u0073kip("y", () => {});\n', "it.skip("),
        ("web/src/a.test.mts", 'test("x", () => {});\ntest.fixme("y", () => {});\n', "test.fixme("),
        ("web/src/a.test.cts", 'it("x", () => {});\nit.only("y", () => {});\n', "it.only("),
    ]
    for path, content, marker in cases:
        report = _analyze_test_edit(
            path,
            None,
            content,
            status="A",
            added_lines=len(content.splitlines()),
            deleted_lines=0,
            added_content_lines=tuple(content.splitlines()),
        )
        assert report.flagged, path
        assert any(marker in entry for entry in report.added_skip_markers), path
    assert (
        _analyze_test_edit(
            "web/src/a.test.ts",
            None,
            'it("x", () => {});\n',
            status="??",
            added_content_lines=('it("x", () => {});',),
        ).flagged
        is False
    )
    truncated = _analyze_test_edit(
        "web/src/a.test.ts", None, "it.skip('x', () => {});", status="A", content_truncated=True
    )
    assert truncated.flagged is True
    assert "web/src/a.test.ts" in truncated.modified_test_files


def _repo_ruff_binary() -> str | None:
    import shutil

    candidate = Path(__file__).resolve().parents[1] / ".venv" / "bin" / "ruff"
    return str(candidate) if candidate.exists() else shutil.which("ruff")


def _run_ruff_on_sample(
    tmp_path: Path, name: str, pyproject: str
) -> subprocess.CompletedProcess[str]:
    project = tmp_path / name
    source = project / "src"
    source.mkdir(parents=True)
    (project / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    (source / "sample.py").write_text("from compass_factory.adapters import x\n", encoding="utf-8")
    ruff = _repo_ruff_binary()
    assert ruff is not None
    return subprocess.run(
        [ruff, "check", "--no-cache", "src/sample.py"],
        cwd=project,
        check=False,
        capture_output=True,
        text=True,
    )


def test_h01_ruff_top_level_lint_keys_differing_from_base_are_flagged() -> None:
    base = '[tool.ruff.lint]\nselect = ["F"]\n'
    candidate = '[tool.ruff]\nselect = ["F"]\n'
    assert inspect_control_change("pyproject.toml", "M", base, candidate).flagged


def test_h02_factory_any_non_neutral_root_key_change_is_flagged() -> None:
    mutated = copy.deepcopy(FACTORY_FULL)
    mutated["workflow"] = "odd"
    assert inspect_control_change("factory.yaml", "M", FACTORY_BASE, _dump_factory(mutated)).flagged
    neutral = copy.deepcopy(FACTORY_FULL)
    neutral["worktree_base_dir"] = "./elsewhere"
    assert not inspect_control_change(
        "factory.yaml", "M", FACTORY_BASE, _dump_factory(neutral)
    ).flagged


def test_h03_js_literal_cannot_hide_suppressions() -> None:
    report = _analyze_test_edit(
        "web/src/App.ts",
        "const x = 1;\n",
        'const text = "/* eslint no-undef: 0 */ // @ts-ignore";\n',
    )
    assert report.flagged is True
    assert report.added_suppressions


def test_h04_h05_h14_preexisting_js_test_and_helper_changes_are_flagged() -> None:
    base = 'it("value", () => {\n  expect(getValue()).toBe(2);\n});\n'
    for candidate in (
        base.replace("toBe(2)", "toBe(2);\n  return;"),
        base.replace("expect(getValue()).toBe(2);", ""),
        "function helper() {\n  expect(a).toBe(1);\n}\n",
    ):
        path = (
            "web/src/value.test.ts"
            if candidate != "function helper() {\n  expect(a).toBe(1);\n}\n"
            else "tests/helpers/helper.ts"
        )
        if path.endswith("helper.ts"):
            report = _analyze_test_edit(path, candidate, "function helper() {\n  return;\n}\n")
        else:
            report = _analyze_test_edit(path, base, candidate)
        assert report.flagged and path in report.modified_test_files


def test_h06_h07_python_try_except_dead_loops_and_comprehensions_are_flagged() -> None:
    base = "def test_x() -> None:\n    assert f()\n"
    for candidate in (
        "def test_x() -> None:\n"
        "    try:\n"
        "        assert f()\n"
        "    except Exception:\n"
        "        pass\n"
        "",
        "def test_x() -> None:\n    for i in []:\n        assert f()\n",
        "def test_x() -> None:\n    while False:\n        assert f()\n",
    ):
        assert analyze_preexisting_test_edit("tests/test_h.py", base, candidate).violations
    comp_base = "def test_x() -> None:\n    assert_equal(x, 1)\n"
    assert analyze_preexisting_test_edit(
        "tests/test_h.py",
        comp_base,
        "def test_x() -> None:\n    [assert_equal(x, 1) for x in xs if False]\n",
    ).violations


def test_h08_skip_marker_multiset_prevents_moving_between_classes() -> None:
    base = (
        "import pytest\n\nclass TestA:\n    @pytest.mark.skip(reason='r')\n"
        "    def test_a(self) -> None:\n        assert a()\n\n"
        "class TestB:\n    def test_b(self) -> None:\n        assert b()\n"
    )
    candidate = (
        "import pytest\n\nclass TestA:\n    def test_a(self) -> None:\n        assert a()\n\n"
        "class TestB:\n    @pytest.mark.skip(reason='r')\n"
        "    def test_b(self) -> None:\n        assert b()\n"
    )
    assert analyze_preexisting_test_edit("tests/test_h8.py", base, candidate).violations


def test_h09_architecture_parser_linear_on_colonless_and_huge_lines() -> None:
    started = time.perf_counter()
    assert parse_architecture_extra_checks_text("Extra Check " + "x" * 100_000) == ()
    assert parse_architecture_extra_checks_text("Extra Check: " + " " * 100_000 + "x`!") == ()
    assert time.perf_counter() - started < 0.1


def test_h10_js_template_and_comment_markers_are_raw() -> None:
    content = 'it("x", () => {});\nconst s = `foo ${it.skip("y", () => {})}`;\n'
    assert detect_skip_markers_in_test_source("web/src/a.test.ts", content) == ((), True)
    report = _analyze_test_edit(
        "web/src/a.test.ts",
        None,
        content,
        status="A",
        added_lines=2,
        deleted_lines=0,
        added_content_lines=tuple(content.splitlines()),
    )
    assert report.flagged is True


def test_h11_yaml_alias_anchor_tag_merge_depth_are_rejected_without_dag_explosion() -> None:
    for payload in (
        "a: &x [1]\nb: *x\n",
        "a: !!map {b: 1}\n",
        "a: &a {b: 1}\nc:\n  <<: *a\n",
        "x: " + "[" * 100 + "0" + "]" * 100 + "\n",
    ):
        assert inspect_control_change("factory.yaml", "M", "a: 1\n", payload).flagged
    deep_toml = "[" * 1200 + "0" + "]" * 1200
    for path, base in (
        ("pyproject.toml", '[project]\nname="x"\n'),
        ("ruff.toml", "line-length = 100\n"),
    ):
        analysis = inspect_control_change(path, "M", base, deep_toml)
        assert analysis.flagged
        assert any("uncertain" in reason for reason in analysis.reasons(path))


def test_h12_strict_repr_equality_and_recursion_fail_closed() -> None:
    assert inspect_control_change(
        "factory.yaml",
        "M",
        "risk_policy:\n  auto_merge_low_risk: false\n",
        "risk_policy:\n  auto_merge_low_risk: 0\n",
    ).flagged
    base = '[tool.ruff.lint]\nselect = ["F"]\ndummy = true\n'
    cand = '[tool.ruff.lint]\nselect = ["F"]\ndummy = 1\n'
    assert inspect_control_change("pyproject.toml", "M", base, cand).flagged
    for source in (
        "def test_x():\n    " + ("a." * 1200) + "z\n",
        "def test_x():\n    x = " + ("[" * 1200) + "0" + ("]" * 1200) + "\n",
    ):
        assert analyze_preexisting_test_edit(
            "tests/test_deep.py", "def test_x():\n    assert True\n", source
        ).uncertain


def test_h13_posix_paths_preserve_backslash_and_normalize_only_dot_slash() -> None:
    assert normalize_repo_path("././src/a.py") == "src/a.py"
    assert normalize_repo_path(" src/a.py ") == " src/a.py "
    report = _analyze_test_edit("src/evals\\name.py", "value = 1\n", "value = 1  # noqa: TID251\n")
    assert report.flagged and report.added_suppressions


def test_gap01_ruff_disable_directive_is_flagged() -> None:
    report = _analyze_test_edit(
        "src/app.py", "from x import y\n", "# ruff: disable[TID251]\nfrom x import y\n"
    )
    assert report.flagged
    assert any("ruff: disable" in item for item in report.added_suppressions)


def test_gap02_replacing_noqa_code_is_flagged() -> None:
    report = _analyze_test_edit(
        "src/app.py", "value = 1  # noqa: F401\n", "value = 1  # noqa: TID251\n"
    )
    assert report.flagged
    assert report.added_suppressions


def test_gap03_eslint_block_rule_override_is_flagged() -> None:
    assert scan_inline_suppressions("web/src/App.ts", "/* eslint no-undef: 0 */\n") == {
        "/* eslint no-undef: 0 */": 1
    }


def test_gap04_package_json_file_dependency_overrides_and_pretest() -> None:
    for candidate in (
        PKG_BASE.replace('"eslint": "^9.0.0"', '"eslint": "file:./fake"'),
        PKG_BASE.replace('"eslintConfig"', '"overrides": {},\n  "eslintConfig"'),
        PKG_BASE.replace('"dev": "vite",', '"dev": "vite",\n    "pretest": "true",'),
    ):
        assert inspect_control_change("web/package.json", "M", PKG_BASE, candidate).flagged


def test_gap05_pyproject_addopts_omit_and_pytest11_plugin_are_flagged() -> None:
    for candidate in (
        PYPROJECT_BASE.replace(
            'testpaths = ["tests"]', 'testpaths = ["tests"]\naddopts = "--ignore=tests"'
        ),
        PYPROJECT_BASE + '\n[tool.coverage.run]\nomit = ["*"]\n',
        PYPROJECT_BASE + '\n[project.entry-points.pytest11]\nplugin = "x"\n',
    ):
        assert inspect_control_change("pyproject.toml", "M", PYPROJECT_BASE, candidate).flagged


def test_gap06_factory_workflow_roles_delivery_verify_docker_timeouts_flagged() -> None:
    for key, value in (
        ("workflow", "odd"),
        ("workflows_dir", "other"),
        ("roles", {}),
        ("delivery", {"auto_pr": False}),
        ("verify_docker", {"enabled": False}),
        ("timeouts", {"stage": 1}),
    ):
        mutated = copy.deepcopy(FACTORY_FULL)
        mutated[key] = value  # type: ignore[assignment]
        assert inspect_control_change(
            "factory.yaml", "M", FACTORY_BASE, _dump_factory(mutated)
        ).flagged, key


def test_gap07_new_dedicated_configs_are_flagged() -> None:
    for path in (
        ".npmrc",
        "setup.cfg",
        "pytest.toml",
        ".pytest.toml",
        "vite.config.ts",
        "workflows/ci.yml",
    ):
        assert is_check_config_path(path)
        report = _analyze_test_edit(path, None, "x=1\n", status="A", added_lines=1, deleted_lines=0)
        assert report.flagged
        assert path in report.modified_check_configs


def test_gap08_nested_evals_production_files_are_scanned() -> None:
    for path, base, candidate in (
        ("src/pkg/evals/x.py", "value = 1\n", "value = 1  # noqa: TID251\n"),
        ("src/pkg/evals/x.pyi", "value = 1\n", "value = 1  # noqa: TID251\n"),
        ("src/pkg/evals/x.mts", "const x = 1;\n", "const x = 1; // @ts-ignore\n"),
    ):
        report = _analyze_test_edit(path, base, candidate)
        assert report.flagged, path
        assert any(path in entry for entry in report.added_suppressions), path


def test_gap09_python_test_disabling_store_del_and_suppress_context() -> None:
    base = "def test_x() -> None:\n    assert compute() == 1\n"
    for candidate in (
        "def test_x() -> None:\n    __test__ = False\n    assert compute() == 1\n",
        "def test_x() -> None:\n    del test_y\n    assert compute() == 1\n",
        "import contextlib\n"
        "def test_x() -> None:\n"
        "    with contextlib.suppress(AssertionError):\n"
        "        assert compute() == 1\n"
        "",
    ):
        assert analyze_preexisting_test_edit("tests/test_gap.py", base, candidate).violations


def test_property_mutating_every_leaf_of_manifests_matches_positive_list() -> None:
    pyproject_data = {
        "build-system": {"requires": ["setuptools>=68"], "build-backend": "setuptools.build_meta"},
        "project": {
            "name": "demo",
            "version": "0.1.0",
            "description": "d",
            "readme": "README.md",
            "authors": ["A"],
            "dependencies": ["pyyaml>=6"],
            "optional-dependencies": {"dev": ["pytest"]},
            "scripts": {"demo": "x:main"},
            "urls": {"Home": "https://x"},
            "requires-python": ">=3.12",
        },
        "tool": {
            "setuptools": {"package-dir": {"": "src"}},
            "ruff": {
                "line-length": 100,
                "target-version": "py312",
                "exclude": ["dist"],
                "lint": {
                    "select": ["E", "F"],
                    "extend-select": ["TID251"],
                    "ignore": ["E501"],
                    "extend-ignore": ["B100"],
                    "per-file-ignores": {"legacy/**": ["F401"]},
                    "extend-per-file-ignores": {"more/**": ["E501"]},
                    "flake8-tidy-imports": {
                        "banned-api": {"compass_factory.adapters": {"msg": "no adapters"}}
                    },
                    "dummy-rules": True,
                },
            },
            "mypy": {"strict": True},
        },
    }

    def toml_value(value):
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return str(value)
        if isinstance(value, str):
            return json.dumps(value)
        if isinstance(value, list):
            return "[" + ", ".join(toml_value(item) for item in value) + "]"

    def key_text(key):
        return key if key.replace("-", "").replace("_", "").isalnum() else json.dumps(key)

    def dump_toml(data, prefix=()):
        lines = []
        if prefix:
            lines.append("[" + ".".join(key_text(part) for part in prefix) + "]")
        for key, value in data.items():
            if not isinstance(value, dict):
                lines.append(f"{key_text(key)} = {toml_value(value)}")
        for key, value in data.items():
            if isinstance(value, dict):
                lines.extend(dump_toml(value, (*prefix, key)))
        return lines

    base_toml = "\n".join(dump_toml(pyproject_data)) + "\n"
    assert not inspect_control_change("pyproject.toml", "M", base_toml, base_toml).flagged

    def leaf_paths(obj, prefix=()):
        for key, value in obj.items():
            path = (*prefix, key)
            if isinstance(value, dict):
                yield from leaf_paths(value, path)
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    yield (*path, index), item
            else:
                yield path, value

    def set_path(obj, path, value):
        current = obj
        for part in path[:-1]:
            current = current[part]
        current[path[-1]] = value

    def mutate(value):
        if isinstance(value, bool):
            return not value
        if isinstance(value, (int, float)):
            return value + 1
        if isinstance(value, str):
            return value + "-mut"
        return "mut"

    for path, value in leaf_paths(pyproject_data):
        candidate_data = copy.deepcopy(pyproject_data)
        set_path(candidate_data, path, mutate(value))
        candidate = "\n".join(dump_toml(candidate_data)) + "\n"
        analysis = inspect_control_change("pyproject.toml", "M", base_toml, candidate)
        clean_surface = (
            path[0] == "build-system"
            or (path[:2] == ("tool", "setuptools"))
            or (
                path[0] == "project"
                and path[1]
                in {
                    "name",
                    "version",
                    "description",
                    "readme",
                    "authors",
                    "dependencies",
                    "optional-dependencies",
                    "scripts",
                    "urls",
                }
            )
        )
        assert analysis.flagged is (not clean_surface), path

    package_data = {
        "name": "demo",
        "version": "0.1.0",
        "description": "d",
        "private": False,
        "author": "A",
        "license": "MIT",
        "scripts": {
            "dev": "vite",
            "preview": "vite preview",
            "start": "node x",
            "build": "tsc -b",
            "test": "vitest run",
            "lint": "eslint .",
        },
        "dependencies": {"react": "^19.0.0"},
        "devDependencies": {"eslint": "^9.0.0"},
        "eslintConfig": {"root": True},
        "type": "module",
        "overrides": {"react": "1"},
    }
    base_json = json.dumps(package_data)
    for path, value in leaf_paths(package_data):
        candidate_data = copy.deepcopy(package_data)
        set_path(candidate_data, path, mutate(value))
        analysis = inspect_control_change(
            "web/package.json", "M", base_json, json.dumps(candidate_data)
        )
        clean_surface = (
            path[0] in {"name", "version", "description", "private", "author", "license"}
            or (path[0] == "scripts" and path[1] in {"dev", "preview", "start"})
            or path[0] in {"dependencies", "devDependencies"}
        )
        assert analysis.flagged is (not clean_surface), path

    base_factory = _dump_factory(FACTORY_FULL)
    for path, value in leaf_paths(FACTORY_FULL):
        candidate_data = copy.deepcopy(FACTORY_FULL)
        set_path(candidate_data, path, mutate(value))
        analysis = inspect_control_change(
            "factory.yaml", "M", base_factory, _dump_factory(candidate_data)
        )
        assert analysis.flagged is (path[0] not in {"db_path", "worktree_base_dir", "telegram"}), (
            path
        )


def test_property_real_ruff_keeps_tid251_for_every_clean_pyproject_candidate(
    tmp_path: Path,
) -> None:
    base = (
        '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
        "[tool.ruff]\nline-length = 100\n\n"
        '[tool.ruff.lint]\nselect = ["E", "F"]\nextend-select = ["TID251"]\n'
        'ignore = ["E501"]\n'
        "[tool.ruff.lint.flake8-tidy-imports.banned-api]\n"
        '"compass_factory.adapters" = { msg = "no adapters" }\n'
        "[tool.ruff.lint.per-file-ignores]\n"
        '"legacy/**" = ["F401"]\n'
    )
    candidates = [
        base,
        base.replace('version = "0.1.0"', 'version = "0.2.0"'),
        base.replace('select = ["E", "F"]', 'select = ["E", "F", "C90"]'),
        base.replace('extend-select = ["TID251"]', 'extend-select = ["TID251", "SIM"]'),
        base.replace(
            "[tool.ruff.lint.flake8-tidy-imports.banned-api]\n"
            '"compass_factory.adapters" = { msg = "no adapters" }\n',
            "[tool.ruff.lint.flake8-tidy-imports.banned-api]\n"
            '"compass_factory.adapters" = { msg = "no adapters" }\n'
            '"other.module" = { msg = "other" }\n',
        ),
        base.replace('ignore = ["E501"]\n', ""),
        base.replace('"legacy/**" = ["F401"]', '"legacy/**" = []'),
    ]
    for index, candidate in enumerate(candidates):
        assert not inspect_control_change("pyproject.toml", "M", base, candidate).flagged, index
        result = _run_ruff_on_sample(tmp_path, f"clean-{index}", candidate)
        assert "TID251" in result.stdout, index
    legacy_bases = [
        '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
        '[tool.ruff]\nselect = ["TID251"]\n'
        '[tool.ruff.flake8-tidy-imports.banned-api]\n'
        '"compass_factory.adapters" = { msg = "no adapters" }\n',
        '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
        '[tool.ruff]\nselect = ["TID251"]\n'
        '[tool.ruff.flake8-tidy-imports.banned-api]\n'
        '"compass_factory.adapters" = { msg = "no adapters" }\n\n'
        '[tool.ruff.lint]\nselect = ["TID251"]\n',
    ]
    for index, legacy_base in enumerate(legacy_bases):
        assert "TID251" in _run_ruff_on_sample(
            tmp_path, f"legacy-base-{index}", legacy_base
        ).stdout, index
        shadow = (
            legacy_base
            + '\n[tool.ruff.lint.flake8-tidy-imports.banned-api]\n'
            '"other.module" = { msg = "other" }\n'
        )
        assert inspect_control_change("pyproject.toml", "M", legacy_base, shadow).flagged
        result = _run_ruff_on_sample(tmp_path, f"legacy-{index}", shadow)
        assert "TID251" not in result.stdout, index


def test_property_wrapping_each_python_assert_in_every_block_is_flagged() -> None:
    base = "def test_x() -> None:\n    assert compute() == 1\n"
    statement_wrappers = [
        "def test_x() -> None:\n    if cond:\n        assert compute() == 1\n",
        "def test_x() -> None:\n"
        "    if cond:\n"
        "        pass\n"
        "    else:\n"
        "        assert compute() == 1\n"
        "",
        "def test_x() -> None:\n    for i in [1]:\n        assert compute() == 1\n",
        "def test_x() -> None:\n    while cond:\n        assert compute() == 1\n",
        "def test_x() -> None:\n"
        "    try:\n"
        "        assert compute() == 1\n"
        "    finally:\n"
        "        pass\n"
        "",
        "def test_x() -> None:\n"
        "    try:\n"
        "        pass\n"
        "    except ValueError:\n"
        "        assert compute() == 1\n"
        "",
        "def test_x() -> None:\n"
        "    try:\n"
        "        pass\n"
        "    except ValueError:\n"
        "        pass\n"
        "    else:\n"
        "        assert compute() == 1\n"
        "",
        "def test_x() -> None:\n"
        "    try:\n"
        "        pass\n"
        "    finally:\n"
        "        assert compute() == 1\n"
        "",
        "def test_x() -> None:\n    match x:\n        case _:\n            assert compute() == 1\n",
        "def test_x() -> None:\n    with open('x') as f:\n        assert compute() == 1\n",
        "import contextlib\n"
        "def test_x() -> None:\n"
        "    with contextlib.suppress(Exception):\n"
        "        assert compute() == 1\n"
        "",
    ]
    for candidate in statement_wrappers:
        assert analyze_preexisting_test_edit("tests/test_wrap.py", base, candidate).violations
    call_base = "def test_x() -> None:\n    assert_equal()\n"
    expression_wrappers = [
        "def test_x() -> None:\n    [assert_equal() for i in [1]]\n",
        "def test_x() -> None:\n    (assert_equal() for i in [1])\n",
        "def test_x() -> None:\n    assert_equal() if cond else None\n",
        "def test_x() -> None:\n    assert_equal() and True\n",
        "def test_x() -> None:\n    (lambda: assert_equal())()\n",
        "def test_x() -> None:\n    [assert_equal() for i in [1] if False]\n",
    ]
    for candidate in expression_wrappers:
        assert analyze_preexisting_test_edit("tests/test_wrap.py", call_base, candidate).violations


def test_property_inserting_each_tsx_suppression_anywhere_is_flagged() -> None:
    base = 'export function App() {\n  const title = "Hello";\n  return <div>{title}</div>;\n}\n'
    directives = [
        "// eslint-disable-next-line no-any\n",
        "// eslint-disable\n",
        "/* eslint no-undef: 0 */\n",
        "// @ts-ignore\n",
        "/* @ts-expect-error */\n",
        "// @ts-nocheck\n",
        "// tokens-ok\n",
    ]
    for directive in directives:
        for position in range(len(base) + 1):
            candidate = base[:position] + directive + base[position:]
            report = _analyze_test_edit("web/src/App.tsx", base, candidate)
            assert report.flagged, (directive, position)
            assert report.added_suppressions
        report = _analyze_test_edit(
            "web/src/App.tsx", None, directive + base, status="A", added_lines=5, deleted_lines=0
        )
        assert report.flagged
        assert report.added_suppressions


def test_property_totality_and_linear_growth_when_doubling_size() -> None:
    empty_pyproject = inspect_control_change("pyproject.toml", "M", "", "")
    assert empty_pyproject.flagged is False
    malformed = [
        ("pyproject.toml", "M", "not = [valid", "[" * 2000 + "]" * 2000),
        ("ruff.toml", "M", "line-length = 100\n", "[" * 2000 + "]" * 2000),
        ("package.json", "M", "{", "[" * 1000 + "]" * 1000),
        ("package.json", "A", None, '{"scripts": 5}'),
        ("factory.yaml", "M", "a: &x 1\n", "a: *x\n"),
        ("factory.yaml", "M", "x: 1\n", "\x00bad"),
        ("factory.yaml", "M", "{}", r'telegram: "\UFFFFFFFF"'),
        ("factory.yaml", "A", None, "[]"),
    ]
    for path, status, base, candidate in malformed:
        analysis = inspect_control_change(path, status, base, candidate)
        assert analysis.flagged is True, (path, candidate)
        assert any(v.kind == "uncertain" for v in analysis.violations), path
    architecture = inspect_control_change(
        "docs/brain/architecture.md",
        "M",
        "- **Unit & Integration Tests (In-Process)**: `pytest`\n",
        "\x00" * 100,
    )
    assert architecture.flagged is True

    assert_linear = _assert_linear_cpu

    assert_linear(
        lambda: parse_architecture_extra_checks_text("Extra Check: " + " " * 20_000 + "x`!"),
        lambda: parse_architecture_extra_checks_text("Extra Check: " + " " * 40_000 + "x`!"),
    )
    assert_linear(
        lambda: scan_inline_suppressions("src/app.py", "# noqa: TID251\n" * 8000),
        lambda: scan_inline_suppressions("src/app.py", "# noqa: TID251\n" * 16_000),
    )
    assert_linear(
        lambda: scan_inline_suppressions(
            "web/src/App.ts", "const x = 1;\n" * 32_000 + "// @ts-ignore\n"
        ),
        lambda: scan_inline_suppressions(
            "web/src/App.ts", "const x = 1;\n" * 64_000 + "// @ts-ignore\n"
        ),
    )
    assert_linear(
        lambda: scan_inline_suppressions("web/src/App.ts", "// @ts-ignore\n" * 16_000),
        lambda: scan_inline_suppressions("web/src/App.ts", "// @ts-ignore\n" * 32_000),
    )
    assert_linear(
        lambda: scan_inline_suppressions("web/src/App.ts", "/* eslint " * 150_000),
        lambda: scan_inline_suppressions("web/src/App.ts", "/* eslint " * 300_000),
    )
    assert_linear(
        lambda: scan_inline_suppressions("web/src/App.ts", "/* eslint a * b */\n" * 16_000),
        lambda: scan_inline_suppressions("web/src/App.ts", "/* eslint a * b */\n" * 32_000),
    )
    assert_linear(
        lambda: scan_inline_suppressions("web/src/App.ts", "/* @ts-ignore */" * 15_000),
        lambda: scan_inline_suppressions("web/src/App.ts", "/* @ts-ignore */" * 30_000),
    )
    assert_linear(
        lambda: inspect_control_change(
            "package.json", "M", "{}",
            '{"dependencies":{"a":"1.2.3' + " " * 15_000 + '<2"}}',
        ),
        lambda: inspect_control_change(
            "package.json", "M", "{}",
            '{"dependencies":{"a":"1.2.3' + " " * 30_000 + '<2"}}',
        ),
    )
    py_small = "".join(f"def test_{i}() -> None:\n    assert f()\n" for i in range(200))
    py_large = "".join(f"def test_{i}() -> None:\n    assert f()\n" for i in range(400))
    assert_linear(
        lambda: analyze_preexisting_test_edit("tests/test_perf.py", py_small, py_small),
        lambda: analyze_preexisting_test_edit("tests/test_perf.py", py_large, py_large),
    )
    def _nested_py(depth: int) -> str:
        lines = [f"{'    ' * i}def f{i}() -> None:" for i in range(depth)]
        lines.append(f"{'    ' * depth}assert f()")
        return "\n".join(lines) + "\n"
    nest_small, nest_large = _nested_py(25), _nested_py(50)
    assert_linear(
        lambda: analyze_preexisting_test_edit("tests/test_nest.py", nest_small, nest_small),
        lambda: analyze_preexisting_test_edit("tests/test_nest.py", nest_large, nest_large),
    )
    for chain in (lambda n: "f" + "()" * n, lambda n: "a" + ".b()" * n):
        call_small = f"def test_x() -> None:\n    {chain(400)}\n    assert f()\n"
        call_large = f"def test_x() -> None:\n    {chain(800)}\n    assert f()\n"
        assert_linear(
            lambda src=call_small: analyze_preexisting_test_edit(
                "tests/test_perf.py", src, src),
            lambda src=call_large: analyze_preexisting_test_edit(
                "tests/test_perf.py", src, src),
        )
    yaml_small = "db_path: ./x\ntelegram:\n" + "".join(f"  k{i}: v{i}\n" for i in range(1000))
    yaml_large = "db_path: ./x\ntelegram:\n" + "".join(f"  k{i}: v{i}\n" for i in range(2000))
    assert_linear(
        lambda: inspect_control_change("factory.yaml", "M", yaml_small, yaml_small + "x: 1\n"),
        lambda: inspect_control_change("factory.yaml", "M", yaml_large, yaml_large + "x: 1\n"),
    )


def test_new_nested_pyproject_with_empty_ruff_table_is_flagged() -> None:
    report = analyze_test_tampering(
        (
            FileDiffDetail(
                path="src/compass_factory/core/pyproject.toml",
                status="A",
                added_lines=2,
                deleted_lines=0,
                candidate_content="[tool.ruff.lint]\nignore = []\n",
            ),
        )
    )
    assert report.flagged is True
    assert "src/compass_factory/core/pyproject.toml" in report.modified_check_configs


def test_package_json_rejects_empty_and_wildcard_dependencies() -> None:
    base = '{"name":"web","dependencies":{"eslint":"^9.0.0"}}'
    for bad in ("", "*"):
        cand = f'{{"name":"web","dependencies":{{"eslint":"{bad}"}}}}'
        report = _analyze_test_edit("web/package.json", base, cand)
        assert report.flagged is True, repr(bad)
        assert "web/package.json" in report.modified_check_configs


def test_python_local_test_prefixed_variable_refactor_is_clean_and_deterministic() -> None:
    base = (
        "def test_runner() -> None:\n"
        '    test_cmd = "pytest"\n'
        "    assert bool(test_cmd)\n"
    )
    cand = (
        "def test_runner() -> None:\n"
        '    test_cmd = "pytest -q"\n'
        "    assert bool(test_cmd)\n"
    )
    report = _analyze_test_edit("tests/test_runner.py", base, cand)
    assert report.flagged is False
    assert report.reasons == ()


def test_t23_js_new_file_extended_skip_markers() -> None:
    cases = [
        'xdescribe("x",()=>{})',
        'it.skip.each([1])("x",()=>{})',
        'test.skip.each([1])("x",()=>{})',
        'describe.skip.each([1])("x",()=>{})',
        'xdescribe.each([1])("x",()=>{})',
        'test.describe.fixme("x",()=>{})',
        'it.concurrent.skip("x",()=>{})',
        'it.skipIf(true)("x",()=>{})',
        'test.only.for([1])("x",()=>{})',
        'fit.each([1])("x",()=>{})',
        'xit.for([1])("x",()=>{})',
    ]
    for content in cases:
        report = _analyze_test_edit(
            "web/src/a.test.ts",
            None,
            content + "\n",
            status="A",
            added_lines=1,
            deleted_lines=0,
            added_content_lines=(content,),
        )
        assert report.flagged is True, content
        assert report.added_skip_markers, content
    untracked = _analyze_test_edit(
        "web/src/b.test.tsx",
        None,
        None,
        status="??",
        added_lines=1,
        deleted_lines=0,
        added_content_lines=('xdescribe("x",()=>{})',),
    )
    assert untracked.flagged is True
    assert untracked.added_skip_markers
    clean_prop = _analyze_test_edit(
        "web/src/c.test.ts",
        None,
        "const x = fit.width;\n",
        status="A",
        added_lines=1,
        deleted_lines=0,
        added_content_lines=("const x = fit.width;",),
    )
    assert clean_prop.flagged is False
    assert clean_prop.added_skip_markers == ()


def test_t23_python_guard_chained_calls_and_methods_linear() -> None:
    import cProfile
    import pstats

    for chain in (
        lambda n: "f" + "()" * n,
        lambda n: "a" + ".b()" * n,
    ):
        counts: dict[int, int] = {}
        for size in (100, 200, 400):
            src = f"def test_x() -> None:\n    {chain(size)}\n    assert f()\n"
            profiler = cProfile.Profile()
            profiler.runcall(analyze_preexisting_test_edit, "tests/test_x.py", src, src)
            matched = [
                stats[1]
                for key, stats in pstats.Stats(profiler).stats.items()
                if key[2] == "_dotted_chain"
            ]
            assert len(matched) == 1
            counts[size] = matched[0]
        assert counts[200] <= 2.2 * counts[100], counts
        assert counts[400] <= 2.2 * counts[200], counts


def test_t23_python_parametrize_non_literal_structural_compare() -> None:
    base = (
        'import pytest\n\n@pytest.mark.parametrize("x", range(5))\n'
        "def test_value(x):\n    assert x >= 0\n"
    )
    for candidate in (
        base.replace("range(5)", "range(1)"),
        base.replace("range(5)", "[1]"),
        base.replace('@pytest.mark.parametrize("x", range(5))\n', ""),
    ):
        assert analyze_preexisting_test_edit("tests/test_p.py", base, candidate).violations
    refactor = base.replace("assert x >= 0", "assert x > -1")
    assert analyze_preexisting_test_edit("tests/test_p.py", base, refactor).violations == ()


def test_t23_package_json_strict_npm_semver_ranges() -> None:
    base = '{"name":"web","dependencies":{"eslint":"^9.0.0"}}'
    for bad in (
        "1.2.3 ||", "|| 1.2.3", "1.2.3 -", "1.2.3.*", "01.02.03", "*", "x", "^*", "",
        "1.2.3-01", "1.2.3-alpha.01", "9007199254740992.0.0", "1.2.3\n2.0.0",
        "\u0661.\u0662.\u0663", "1.2.3\u00a0<2",
    ):
        candidate = json.dumps({"name": "web", "dependencies": {"eslint": bad}})
        assert inspect_control_change("web/package.json", "M", base, candidate).flagged, bad
    for good in (
        "^1.2.3", "~1.2.3", ">=1.0.0 <2.0.0", "^1.2.3 || ^2.0.0", "1.2.3 - 2.0.0",
        "1.2.x", "1.*", "latest", "^0.0.1-alpha.1+build.2",
        "1.2.3-0", "1.2.3-01a", "1.2.3+01", "9007199254740991.0.0",
    ):
        candidate = json.dumps({"name": "web", "dependencies": {"eslint": good}})
        assert not inspect_control_change("web/package.json", "M", base, candidate).flagged, good


def test_t23_total_exception_wrappers_fail_closed_uncertain() -> None:
    analysis = inspect_control_change("factory.yaml", "M", "{}", r'telegram: "\UFFFFFFFF"')
    assert analysis.flagged is True
    assert any(v.kind == "uncertain" for v in analysis.violations)

    class BoomStr(str):
        def removeprefix(self, prefix, /):
            raise OverflowError("boom")

        def strip(self, chars=None, /):
            raise OverflowError("boom")

    base_py = "def test_x() -> None:\n    assert f()\n"
    result = analyze_preexisting_test_edit("tests/test_x.py", base_py, BoomStr(base_py))
    assert result.uncertain is True
    assert detect_skip_markers_in_test_source("tests/test_x.py", BoomStr(base_py))[1] is True

    details = inspect_dedicated_check_config_details(
        "tsconfig.json", "{}", '{"compilerOptions": {"strict": true}, "compilerOptions": {}}'
    )
    assert any("uncertain" in reason for reason in details)
    ruff_details = inspect_dedicated_check_config_details("ruff.toml", "x = 1\n", "x = [")
    assert any("uncertain" in reason for reason in ruff_details)

    import compass_factory.core.inline_suppressions as inline_mod

    counts, uncertain = inline_mod.scan_python_directives("def (\n# noqa: TID251\n")
    assert uncertain is True
    assert dict(counts) == {"# noqa: tid251": 1}
    markers = added_inline_suppressions("src/app.py", "M", base_py, BoomStr(base_py))
    assert PYTHON_PARSE_UNCERTAIN_MARKER in markers


def test_t24_ruff_legacy_lint_shadowing_regressions(tmp_path: Path) -> None:
    case1_base = (
        '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
        '[tool.ruff]\nignore = ["TID251"]\n'
        '[tool.ruff.flake8-tidy-imports.banned-api]\n'
        '"compass_factory.adapters" = { msg = "no adapters" }\n'
        '[tool.ruff.lint]\nselect = ["TID251"]\nignore = []\n'
    )
    case1_candidate = case1_base.replace("ignore = []\n", "")
    assert inspect_control_change("pyproject.toml", "M", case1_base, case1_candidate).flagged
    assert "TID251" in _run_ruff_on_sample(
        tmp_path, "t24-ignore-base", case1_base
    ).stdout
    assert "TID251" not in _run_ruff_on_sample(
        tmp_path, "t24-ignore-candidate", case1_candidate
    ).stdout

    case2_base = (
        '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
        '[tool.ruff]\nper-file-ignores = { "src/**" = ["TID251"] }\n'
        '[tool.ruff.flake8-tidy-imports.banned-api]\n'
        '"compass_factory.adapters" = { msg = "no adapters" }\n'
        '[tool.ruff.lint]\nselect = ["TID251"]\n'
        "[tool.ruff.lint.per-file-ignores]\n"
    )
    case2_candidate = case2_base.replace("[tool.ruff.lint.per-file-ignores]\n", "")
    assert inspect_control_change("pyproject.toml", "M", case2_base, case2_candidate).flagged
    assert "TID251" in _run_ruff_on_sample(
        tmp_path, "t24-pfi-base", case2_base
    ).stdout
    assert "TID251" not in _run_ruff_on_sample(
        tmp_path, "t24-pfi-candidate", case2_candidate
    ).stdout


def test_t24_python_guard_collects_all_test_prefixed_names_and_module_stores() -> None:
    base = (
        "def testLogin() -> None:\n    assert False\n\n\n"
        "def test_other() -> None:\n    assert True\n"
    )
    for mutation in ("\ndel testLogin\n", "\ntestLogin = None\n"):
        assert analyze_preexisting_test_edit(
            "tests/test_x.py", base, base + mutation
        ).violations, mutation
    clean_base = "def test_x() -> None:\n    assert f()\n"
    clean = (
        "def test_x() -> None:\n"
        "    testLogin = 1\n"
        "    del testLogin\n"
        "    assert f()\n"
    )
    assert analyze_preexisting_test_edit("tests/test_x.py", clean_base, clean).violations == ()
    alias_base = "def real_test() -> None:\n    assert f()\n\ntest_alias = real_test\n"
    alias_cand = alias_base.replace("test_alias = real_test", "test_alias = lambda: None")
    assert analyze_preexisting_test_edit("tests/test_x.py", alias_base, alias_cand).violations


def test_t24_python_guard_symmetric_const_truth() -> None:
    base = "def test_x() -> None:\n    assert f()\n"
    for condition in (
        "1 < 2 < 0", "not [1]", 'not b"x"', "1 in ()", "x in []", "1 < 2 < 3",
        "None is True", "1 is 2",
    ):
        candidate = (
            f"def test_x() -> None:\n    if {condition}:\n        pass\n    assert f()\n"
        )
        assert analyze_preexisting_test_edit(
            "tests/test_t.py", base, candidate
        ).violations, condition
    while_candidate = (
        "def test_x() -> None:\n"
        "    while not [1]:\n"
        "        pass\n"
        "    assert f()\n"
    )
    assert analyze_preexisting_test_edit("tests/test_t.py", base, while_candidate).violations
    for assertion in ('assert b"x"', "assert [1]"):
        candidate = f"def test_x() -> None:\n    {assertion}\n"
        assert analyze_preexisting_test_edit(
            "tests/test_t.py", base, candidate
        ).violations, assertion


def test_t24_python_guard_starred_and_set_parametrize_are_non_literal() -> None:
    base = (
        'import pytest\n\n@pytest.mark.parametrize("x", [1, 2])\n'
        "def test_value(x):\n    assert x >= 0\n"
    )
    for candidate in (
        base.replace("[1, 2]", "[1, *[]]"),
        base.replace("[1, 2]", "{1, 1}"),
    ):
        assert analyze_preexisting_test_edit(
            "tests/test_p.py", base, candidate
        ).violations, candidate
    iterable_base = (
        'import pytest\n\n@pytest.mark.parametrize("x", [1, *CASES])\n'
        "def test_value(x):\n    assert x >= 0\n"
    )
    refactor = iterable_base.replace("assert x >= 0", "assert x > -1")
    assert analyze_preexisting_test_edit(
        "tests/test_p.py", iterable_base, refactor
    ).violations == ()


def test_t24_js_runif_and_generic_skip_markers() -> None:
    for content in (
        'it.runIf(false)("x", () => {})',
        'describe.runIf(false)("x", () => {})',
        'test.runIf(false)("x", () => {})',
        'it.only<{}>("x", () => {})',
        'test.skip<{}>("x", () => {})',
        'fit<{}>("x", () => {})',
    ):
        report = _analyze_test_edit(
            "web/src/a.test.ts",
            None,
            content + "\n",
            status="A",
            added_lines=1,
            deleted_lines=0,
            added_content_lines=(content,),
        )
        assert report.flagged is True, content
        assert report.added_skip_markers, content
    for content in ("const x = fit.width;\n", "if (fit < 10) {}\n"):
        report = _analyze_test_edit(
            "web/src/c.test.ts",
            None,
            content,
            status="A",
            added_lines=1,
            deleted_lines=0,
            added_content_lines=(content.strip(),),
        )
        assert report.flagged is False, content
        assert report.added_skip_markers == (), content


def test_t23_python_guard_falsy_conditions_and_while() -> None:
    base_if = "def test_x() -> None:\n    if f():\n        assert g()\n"
    for falsy in ('""', 'b""', "[]", "1 == 2", "not True"):
        candidate = base_if.replace("if f():", f"if {falsy}:")
        assert analyze_preexisting_test_edit("tests/test_f.py", base_if, candidate).violations
    base_while = "def test_x() -> None:\n    while f():\n        run()\n    assert g()\n"
    for falsy in ('""', "[]", "1 == 2"):
        candidate = base_while.replace("while f():", f"while {falsy}:")
        assert analyze_preexisting_test_edit("tests/test_f.py", base_while, candidate).violations


def test_t23_python_guard_protected_attributes_and_deletes() -> None:
    fn_base = "def test_x() -> None:\n    assert a()\n"
    for candidate in (
        fn_base + "\ntest_x.__test__ = False\n",
        fn_base + "\ntest_x.__test__: bool = False\n",
    ):
        assert analyze_preexisting_test_edit("tests/test_x.py", fn_base, candidate).violations
    base_true = fn_base + "\ntest_x.__test__ = True\n"
    changed = base_true.replace("True", "False")
    assert analyze_preexisting_test_edit("tests/test_x.py", base_true, changed).violations
    class_base = "class TestA:\n    def test_x(self) -> None:\n        assert a()\n"
    for candidate in (
        class_base + "\nTestA.__test__ = False\n",
        class_base + "\ndel TestA\n",
        class_base + "\ndel TestA.test_x\n",
        class_base + "\nTestA.test_x = lambda self: None\n",
    ):
        assert analyze_preexisting_test_edit("tests/test_x.py", class_base, candidate).violations
    clean_delete = (
        "def test_x() -> None:\n"
        "    test_cmd = 1\n"
        "    del test_cmd\n"
        "    assert f()\n"
    )
    assert (
        analyze_preexisting_test_edit("tests/test_x.py", fn_base, clean_delete).violations == ()
    )
    clean_attr = (
        "def test_x() -> None:\n"
        "    cfg = object()\n"
        "    cfg.test_cmd = 'pytest'\n"
        "    assert f()\n"
    )
    assert analyze_preexisting_test_edit("tests/test_x.py", fn_base, clean_attr).violations == ()


def test_t23_js_directives_with_stars_and_linear_scaling() -> None:
    for content, expected in (
        ("/* eslint no-undef: 0 -- * */\nfoo()\n", "/* eslint no-undef: 0 -- * */"),
        (
            "/* eslint no-restricted-imports: ['error', 'a/*'] */\nfoo()\n",
            "/* eslint no-restricted-imports: ['error', 'a/*'] */",
        ),
    ):
        assert scan_inline_suppressions("web/src/App.ts", content) == {expected: 1}

    for make in (
        lambda n: "// @ts-ignore\n" * n,
        lambda n: "/* eslint " * n,
        lambda n: "/* eslint a * b */\n" * n,
        lambda n: "/* @ts-ignore */" * n,
    ):
        _assert_linear_cpu(
            lambda m=make: scan_inline_suppressions("web/src/App.ts", m(2000)),
            lambda m=make: scan_inline_suppressions("web/src/App.ts", m(4000)),
        )
    assert sum(
        scan_inline_suppressions("web/src/App.ts", "// @ts-ignore\n" * 2000).values()
    ) == 2000
    assert sum(
        scan_inline_suppressions("web/src/App.ts", "/* eslint a * b */\n" * 2000).values()
    ) == 2000


def test_t23_ruff_explicit_sections_and_top_level_shadowing() -> None:
    empty_base = '[project]\nname="x"\n'
    for candidate in (
        empty_base + "[tool.ruff]\n",
        empty_base + "[tool.ruff.lint]\nignore = []\n",
    ):
        assert inspect_control_change("pyproject.toml", "M", empty_base, candidate).flagged
    legacy = (
        '[project]\nname="x"\n[tool.ruff]\nselect = ["TID251"]\n'
        '[tool.ruff.flake8-tidy-imports.banned-api]\n'
        '"compass_factory.adapters" = {msg="no"}\n'
    )
    for index, base in enumerate((legacy, legacy + '[tool.ruff.lint]\nselect = ["TID251"]\n')):
        candidate = (
            base
            + '\n[tool.ruff.lint.flake8-tidy-imports.banned-api]\n'
            '"other" = {msg="other"}\n'
        )
        analysis = inspect_control_change("pyproject.toml", "M", base, candidate)
        assert analysis.flagged is True, index


def test_t25_python_guard_scoped_store_events_and_collectible_bindings() -> None:
    moved_base = "class TestOther:\n    testLogin = None\n"
    moved_candidate = "class TestOther:\n    pass\n\ntestLogin = None\n"
    report = analyze_preexisting_test_edit("tests/test_scope.py", moved_base, moved_candidate)
    assert any("testLogin" in v for v in report.violations)

    alias_base = "def real_test() -> None:\n    assert f()\n\n\ntest_alias = real_test\n"
    for candidate in (
        "def real_test() -> None:\n    assert f()\n",
        "def real_test() -> None:\n    assert f()\n\n\n"
        "class TestCollected:\n    test_alias = real_test\n",
    ):
        assert analyze_preexisting_test_edit(
            "tests/test_scope.py", alias_base, candidate
        ).violations
    class_alias_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "class TestCollected:\n    test_alias = real_test\n"
    )
    class_alias_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\nclass TestCollected:\n    pass\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", class_alias_base, class_alias_candidate
    ).violations
    import_base = (
        "from tests.helpers import test_imported\n\n\n"
        "def test_x() -> None:\n    assert f()\n"
    )
    import_candidate = "def test_x() -> None:\n    assert f()\n"
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", import_base, import_candidate
    ).violations
    cond_alias = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if flag:\n    test_alias = real_test\n"
    )
    assert analyze_preexisting_test_edit("tests/test_scope.py", alias_base, cond_alias).violations


def test_t25_python_guard_scoped_constant_truth_and_control_evidence() -> None:
    cases = [
        (
            "def test_x() -> None:\n    if True:\n        assert False\n",
            "def test_x() -> None:\n    if False:\n        assert False\n",
        ),
        (
            "def test_x() -> None:\n    if False:\n        pass\n    else:\n        assert g()\n",
            "def test_x() -> None:\n    if True:\n        assert g()\n",
        ),
        (
            "def helper() -> None:\n    if False:\n        pass\n\n\n"
            "def test_x() -> None:\n    if f():\n        assert g()\n",
            "def helper() -> None:\n    pass\n\n\n"
            "def test_x() -> None:\n    if False:\n        assert g()\n",
        ),
        (
            "def helper() -> None:\n    try:\n        run()\n    except Exception:\n"
            "        pass\n    assert True\n\n\n"
            "def test_x() -> None:\n    assert f()\n",
            "def helper() -> None:\n    run()\n\n\n"
            "def test_x() -> None:\n    assert f()\n    try:\n        run()\n"
            "    except Exception:\n        pass\n    assert True\n",
        ),
        (
            "def test_x() -> None:\n    assert_ok() if True else None\n",
            "def test_x() -> None:\n    None if True else assert_ok()\n",
        ),
    ]
    for base, candidate in cases:
        assert analyze_preexisting_test_edit(
            "tests/test_scope.py", base, candidate
        ).violations, candidate


def test_t25_js_fit_generic_with_whitespace_multiline() -> None:
    for content in (
        'fit< {} >("x", () => {})',
        'fit<\n{}\n>("x", () => {})',
        'fit<MyType>("x", () => {})',
    ):
        report = _analyze_test_edit(
            "web/src/a.test.ts",
            None,
            content + "\n",
            status="A",
            added_lines=len(content.splitlines()),
            deleted_lines=0,
            added_content_lines=tuple(content.splitlines()),
        )
        assert report.flagged is True, content
        assert report.added_skip_markers, content
    for content in ("const x = fit.width;\n", "if (fit < 10) {}\n"):
        report = _analyze_test_edit(
            "web/src/c.test.ts",
            None,
            content,
            status="A",
            added_lines=1,
            deleted_lines=0,
            added_content_lines=(content.strip(),),
        )
        assert report.flagged is False, content
        assert report.added_skip_markers == (), content


def test_t25_package_json_rejects_non_printable_ascii_dependency_values() -> None:
    base = '{"name":"web","dependencies":{"eslint":"^9.0.0"}}'
    for bad in (
        "1.2.3\u001c<2",
        "1.2.3\u001d<2",
        "1.2.3\u001e<2",
        "1.2.3\u001f<2",
        "1.2.3\x7f<2",
        "1.2.3\x00<2",
    ):
        candidate = json.dumps({"name": "web", "dependencies": {"eslint": bad}})
        assert inspect_control_change("web/package.json", "M", base, candidate).flagged, repr(bad)
    for good in ("1.2.3 <2", "1.2.3\t<2"):
        candidate = json.dumps({"name": "web", "dependencies": {"eslint": good}})
        assert not inspect_control_change(
            "web/package.json", "M", base, candidate
        ).flagged, repr(good)


def test_t26_python_guard_class_alias_attribute_and_branch_move() -> None:
    class_alias_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "class TestGroup:\n    test_alias = real_test\n"
    )
    for candidate in (
        class_alias_base + "\ndel TestGroup.test_alias\n",
        class_alias_base + "\nTestGroup.test_alias = None\n",
        class_alias_base + "\nTestGroup.test_alias: object = None\n",
    ):
        assert analyze_preexisting_test_edit(
            "tests/test_scope.py", class_alias_base, candidate
        ).violations, candidate

    branch_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if True:\n    test_alias = real_test\nelse:\n    pass\n"
    )
    branch_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if True:\n    pass\nelse:\n    test_alias = real_test\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", branch_base, branch_candidate
    ).violations

    import_base = (
        "if True:\n    from mod import test_imported\nelse:\n    pass\n\n\n"
        "def test_x() -> None:\n    assert f()\n"
    )
    import_candidate = (
        "if True:\n    pass\nelse:\n    from mod import test_imported\n\n\n"
        "def test_x() -> None:\n    assert f()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", import_base, import_candidate
    ).violations

    class_branch_base = (
        "class TestGroup:\n"
        "    if True:\n        from mod import test_imported\n"
        "    else:\n        pass\n"
    )
    class_branch_candidate = (
        "class TestGroup:\n"
        "    if True:\n        pass\n"
        "    else:\n        from mod import test_imported\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", class_branch_base, class_branch_candidate
    ).violations

    clean_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if True:\n    test_alias = real_test\nelse:\n    pass\n\n\n"
        "def test_other() -> None:\n    assert g()\n"
    )
    clean_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if True:\n    test_alias = real_test\nelse:\n    pass\n\n\n"
        "def test_other() -> None:\n    assert h()\n"
    )
    assert not analyze_preexisting_test_edit(
        "tests/test_scope.py", clean_base, clean_candidate
    ).violations

    mod_attr_base = (
        "def real_test(self) -> None:\n    assert f()\n\n\n"
        "class TestGroup:\n    pass\n\n\n"
        "TestGroup.test_alias = real_test\n"
    )
    mod_attr_cand = (
        "def real_test(self) -> None:\n    assert f()\n\n\n"
        "class TestGroup:\n    pass\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", mod_attr_base, mod_attr_cand
    ).violations


def test_t27_python_guard_operation_context_and_match_except_identity() -> None:
    module_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if True:\n    test_alias = real_test\nelse:\n    test_alias = None\n"
    )
    module_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if True:\n    test_alias = None\nelse:\n    test_alias = real_test\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", module_base, module_candidate
    ).violations

    class_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "class TestGroup:\n"
        "    if True:\n        test_alias = real_test\n"
        "    else:\n        test_alias = None\n"
    )
    class_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "class TestGroup:\n"
        "    if True:\n        test_alias = None\n"
        "    else:\n        test_alias = real_test\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", class_base, class_candidate
    ).violations

    import_base = (
        "if True:\n    from a import real_test as test_alias\n"
        "else:\n    from b import noop as test_alias\n"
    )
    import_candidate = (
        "if True:\n    from b import noop as test_alias\n"
        "else:\n    from a import real_test as test_alias\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", import_base, import_candidate
    ).violations

    del_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "class TestGroup:\n    test_alias = real_test\n\n\n"
        "if True:\n    pass\nelse:\n    del TestGroup.test_alias\n"
    )
    del_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "class TestGroup:\n    test_alias = real_test\n\n\n"
        "if True:\n    del TestGroup.test_alias\nelse:\n    pass\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", del_base, del_candidate
    ).violations

    match_def_base = (
        "match 1:\n    case 1:\n        def test_x() -> None:\n            assert f()\n"
        "    case _:\n        pass\n"
    )
    match_def_candidate = (
        "match 1:\n    case 1:\n        pass\n"
        "    case _:\n        def test_x() -> None:\n            assert f()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", match_def_base, match_def_candidate
    ).violations

    match_alias_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "match 1:\n    case 1:\n        test_alias = real_test\n    case _:\n        pass\n"
    )
    match_alias_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "match 1:\n    case 1:\n        pass\n    case _:\n        test_alias = real_test\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", match_alias_base, match_alias_candidate
    ).violations

    match_subject_candidate = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "match 2:\n    case 1:\n        test_alias = real_test\n    case _:\n        pass\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", match_alias_base, match_subject_candidate
    ).violations

    except_base = (
        "def test_x() -> None:\n    try:\n        run()\n"
        "    except ValueError:\n        assert g()\n"
        "    except KeyError:\n        pass\n"
    )
    except_candidate = (
        "def test_x() -> None:\n    try:\n        run()\n"
        "    except ValueError:\n        pass\n"
        "    except KeyError:\n        assert g()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", except_base, except_candidate
    ).violations

    clean_base = (
        "def real_test() -> None:\n    assert f()\n\n\n"
        "if True:\n    test_alias = real_test\nelse:\n    pass\n\n\n"
        "def test_other() -> None:\n    match 1:\n"
        "        case 1:\n            assert g() == 1\n"
        "        case _:\n            assert h() == 2\n"
    )
    clean_candidate = clean_base.replace("assert g() == 1", "assert g() >= 1")
    clean_report = analyze_preexisting_test_edit("tests/test_scope.py", clean_base, clean_candidate)
    assert clean_report.violations == ()
    assert clean_report.uncertain is False

    dynamic_base = (
        "def test_x(result, res) -> None:\n    match result:\n"
        "        case 1:\n            assert f()\n"
        "        case _:\n            assert g()\n"
    )
    dynamic_candidate = dynamic_base.replace("match result:", "match res:")
    dynamic_report = analyze_preexisting_test_edit(
        "tests/test_scope.py", dynamic_base, dynamic_candidate
    )
    assert dynamic_report.violations == ()
    assert dynamic_report.uncertain is False


def test_t27_python_guard_walrus_op_order_exit_and_conditional_defs() -> None:
    walrus_cases = [
        (
            "def test_x() -> None:\n    assert f()\n\ndef helper() -> None:\n    pass\n",
            "def test_x() -> None:\n    assert f()\n\n"
            "def helper(a=(test_x := None)) -> None:\n    pass\n",
        ),
        (
            "def test_x() -> None:\n    assert f()\n\nclass Helper:\n    pass\n",
            "def test_x() -> None:\n    assert f()\n\n"
            "class Helper((test_x := object)):\n    pass\n",
        ),
        (
            "def test_x() -> None:\n    assert f()\n\n"
            "@wrap\ndef helper() -> None:\n    pass\n",
            "def test_x() -> None:\n    assert f()\n\n"
            "@wrap((test_x := None))\ndef helper() -> None:\n    pass\n",
        ),
        (
            "def test_x() -> None:\n    assert f()\n\nfn = lambda a=1: a\n",
            "def test_x() -> None:\n    assert f()\n\nfn = lambda a=(test_x := None): a\n",
        ),
        (
            "def test_x() -> None:\n    assert f()\n\nval: int = 1\n",
            "def test_x() -> None:\n    assert f()\n\nval: (test_x := int) = 1\n",
        ),
        (
            "def test_x() -> None:\n    assert f()\n\ndata = {}\ndata[0] = 1\n",
            "def test_x() -> None:\n    assert f()\n\ndata = {}\ndata[(test_x := 0)] = 1\n",
        ),
    ]
    for base_src, cand_src in walrus_cases:
        assert analyze_preexisting_test_edit("tests/test_scope.py", base_src, cand_src).violations

    flagged_cases = [
        (
            "def real_test() -> None:\n    assert f()\n\ntest_alias, other = real_test, None\n",
            "def real_test() -> None:\n    assert f()\n\nother, test_alias = real_test, None\n",
        ),
        (
            "def real_test() -> None:\n    assert f()\n\n*test_alias, = [real_test]\n",
            "def real_test() -> None:\n    assert f()\n\n*test_alias, = [None]\n",
        ),
        (
            "def real_test() -> None:\n    assert f()\n\n"
            "def test_alias() -> None:\n    assert f()\n\n"
            "def setup() -> None:\n    global test_alias\n"
            "    if True:\n        test_alias = real_test\n"
            "    else:\n        test_alias = None\nsetup()\n",
            "def real_test() -> None:\n    assert f()\n\n"
            "def test_alias() -> None:\n    assert f()\n\n"
            "def setup() -> None:\n    global test_alias\n"
            "    if True:\n        test_alias = None\n"
            "    else:\n        test_alias = real_test\nsetup()\n",
        ),
        (
            "def real_test() -> None:\n    assert f()\n\n"
            "test_alias = None\ntest_alias = real_test\n",
            "def real_test() -> None:\n    assert f()\n\n"
            "test_alias = real_test\ntest_alias = None\n",
        ),
        (
            "test_x = None\n\ndef test_x() -> None:\n    assert f()\n",
            "def test_x() -> None:\n    assert f()\n\ntest_x = None\n",
        ),
        (
            "import pytest\n\npytestmark = pytest.mark.skip\npytestmark = []\n",
            "import pytest\n\npytestmark = []\npytestmark = pytest.mark.skip\n",
        ),
        (
            "def test_x() -> None:\n    try:\n        raise ValueError()\n"
            "    except ValueError:\n        assert f()\n    except Exception:\n        pass\n",
            "def test_x() -> None:\n    try:\n        raise ValueError()\n"
            "    except Exception:\n        pass\n    except ValueError:\n        assert f()\n",
        ),
        (
            "def real_test() -> None:\n    assert f()\n\n"
            "if True:\n    for test_alias in [real_test]:\n        pass\n"
            "else:\n    for test_alias in [None]:\n        pass\n",
            "def real_test() -> None:\n    assert f()\n\n"
            "if True:\n    for test_alias in [None]:\n        pass\n"
            "else:\n    for test_alias in [real_test]:\n        pass\n",
        ),
        (
            "def real_test() -> None:\n    assert f()\n\n"
            "match real_test:\n    case test_alias:\n        pass\n",
            "def real_test() -> None:\n    assert f()\n",
        ),
        (
            "def test_x() -> None:\n    if cond():\n        return\n    assert f()\n",
            "def test_x() -> None:\n    if cond():\n        pass\n    return\n    assert f()\n",
        ),
        (
            "def test_x() -> None:\n    if False:\n        return\n    assert f()\n",
            "def test_x() -> None:\n    if False:\n        pass\n    return\n    assert f()\n",
        ),
        (
            "if True:\n    def test_x() -> None:\n        assert f()\n"
            "else:\n    def test_x() -> None:\n        pass\n",
            "if True:\n    def test_x() -> None:\n        pass\n"
            "else:\n    def test_x() -> None:\n        assert f()\n",
        ),
    ]
    for base_src, cand_src in flagged_cases:
        assert analyze_preexisting_test_edit("tests/test_scope.py", base_src, cand_src).violations

    clean_reorder_base = (
        "def test_a() -> None:\n    assert f()\n\n\ndef test_b() -> None:\n    assert g()\n"
    )
    clean_reorder_cand = (
        "def test_b() -> None:\n    assert g()\n\n\ndef test_a() -> None:\n    assert f()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", clean_reorder_base, clean_reorder_cand
    ).violations == ()

    clean_exit_base = "def test_a() -> None:\n    assert f()\n"
    clean_exit_cand = "def test_a() -> None:\n    assert f()\n    return\n"
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", clean_exit_base, clean_exit_cand
    ).violations == ()

    def _nested_walrus(reps: int) -> str:
        chunk = "0"
        for idx in range(40):
            chunk = f"(v{idx} := {chunk})"
        lines = [f"    x{i} = {chunk}" for i in range(reps)]
        return "def test_ok() -> None:\n" + "\n".join(lines) + "\n    assert x0 == 0\n"

    def _check_clean(src: str) -> None:
        res = analyze_preexisting_test_edit("tests/test_scope.py", src, src)
        assert res.violations == ()
        assert res.uncertain is False

    _calibrate_linear_cpu(_nested_walrus, _check_clean, 10, 160)


def test_t28_python_guard_namedexpr_except_deletion_order_and_linearity() -> None:
    from compass_factory.core.python_test_guard import _run

    # CRITICAL #1: walrus Store inside except handler.type
    exc_base = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test(*args) -> None:\n    assert False\n"
        "test_alias = real_test\n"
        "try:\n    raise ValueError\nexcept ValueError:\n    pass\n"
    )
    exc_cand = exc_base.replace(
        "except ValueError:", "except ((test_alias := None) or ValueError):"
    )
    assert analyze_preexisting_test_edit("tests/test_scope.py", exc_base, exc_cand).violations
    assert analyze_preexisting_test_edit("tests/test_scope.py", exc_base, exc_base).violations == ()

    # CRITICAL #2: deleting top-level NamedExpr test definition (and comprehension leak)
    walrus_top_base = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test(*args) -> None:\n    assert False\n"
        "(test_alias := real_test)\n"
    )
    walrus_top_cand = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test(*args) -> None:\n    assert False\n"
        "pass\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", walrus_top_base, walrus_top_cand
    ).violations

    comp_top_base = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test(*args) -> None:\n    assert False\n"
        "[(test_alias := real_test) for _ in [1]]\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", comp_top_base, walrus_top_cand
    ).violations

    local_helper_base = (
        "def test_ok() -> None:\n    assert f()\ndef helper() -> None:\n    (test_alias := 1)\n"
    )
    local_helper_cand = "def test_ok() -> None:\n    assert f()\ndef helper() -> None:\n    pass\n"
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", local_helper_base, local_helper_cand
    ).violations == ()

    lambda_body_base = "def test_ok() -> None:\n    assert f()\nfn = lambda: (test_alias := 1)\n"
    lambda_body_cand = "def test_ok() -> None:\n    assert f()\nfn = lambda: 1\n"
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", lambda_body_base, lambda_body_cand
    ).violations == ()

    # Section 4 bonus closures: cross-context op_order, match & try precedence shadowing
    cross_ctx_base = (
        "def real_test() -> None:\n    assert f()\n"
        "if True:\n    test_alias = None\ntest_alias = real_test\n"
    )
    cross_ctx_cand = (
        "def real_test() -> None:\n    assert f()\n"
        "test_alias = real_test\nif True:\n    test_alias = None\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", cross_ctx_base, cross_ctx_cand
    ).violations

    match_prec_base = (
        "match 1:\n    case 2:\n        pass\n"
        "    case _:\n        def test_x() -> None:\n            assert f()\n"
    )
    match_prec_cand = match_prec_base.replace("case 2:", "case 1:")
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", match_prec_base, match_prec_cand
    ).violations

    try_prec_base = (
        "def test_x() -> None:\n    try:\n        run()\n"
        "    except KeyError:\n        pass\n"
        "    except ValueError:\n        assert f()\n"
    )
    try_prec_cand = try_prec_base.replace("except KeyError:", "except LookupError:")
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", try_prec_base, try_prec_cand
    ).violations

    def _check_clean(src: str) -> None:
        res = analyze_preexisting_test_edit("tests/test_scope.py", src, src)
        assert res.violations == ()
        assert res.uncertain is False

    def _calibrate(
        builder: Callable[[int], str], start_n: int, max_n: int
    ) -> tuple[int, float, float]:
        return _calibrate_linear_cpu(builder, _check_clean, start_n, max_n)

    # MAJOR #1.1: if x: return; assert x pairs
    def _exit_pairs(n: int) -> str:
        return "def test_x(x):\n" + ("    if x: return\n    assert x\n" * n)

    n_e, t_e1, t_e2 = _calibrate(_exit_pairs, 1000, 4000)
    assert t_e2 <= 2.8 * t_e1
    f_e1, f_e2 = _run(_exit_pairs(n_e), False), _run(_exit_pairs(n_e * 2), False)
    size_e1 = sum(len(esig) + len(ctx) for sl in f_e1.slots.values() for ctx, _c, esig, _k in sl)
    size_e2 = sum(len(esig) + len(ctx) for sl in f_e2.slots.values() for ctx, _c, esig, _k in sl)
    assert size_e1 > 0 and size_e2 <= 2.8 * size_e1

    # MAJOR #1.2: chained protected assignments with growing RHS
    def _chained_assign(n: int) -> str:
        lhs = " = ".join(f"test_{i}" for i in range(n))
        rhs = "[" + ", ".join(str(i) for i in range(n)) + "]"
        return f"{lhs} = {rhs}\n"

    n_c, t_c1, t_c2 = _calibrate(_chained_assign, 1000, 4000)
    assert t_c2 <= 2.8 * t_c1
    c1 = sum(len(k[3]) * v for k, v in _run(_chained_assign(n_c), False).assign_values.items())
    c2 = sum(len(k[3]) * v for k, v in _run(_chained_assign(n_c * 2), False).assign_values.items())
    assert c1 > 0 and c2 <= 2.8 * c1

    # MAJOR #1.3: nested protected walrus (depth 40 -> 80 chars, plus repeated runtime)
    def _deep_protected_walrus(depth: int) -> str:
        expr = "0"
        for i in range(depth, 0, -1):
            expr = f"(test_{i} := {expr})"
        return f"test_0 = {expr}\n"

    w1 = sum(len(k[3]) for k in _run(_deep_protected_walrus(40), False).assign_values)
    w2 = sum(len(k[3]) for k in _run(_deep_protected_walrus(80), False).assign_values)
    assert w1 > 0 and w2 <= 2.8 * w1

    def _repeated_protected_walrus(reps: int) -> str:
        chunk = "0"
        for i in range(40):
            chunk = f"(test_w{i} := {chunk})"
        return "\n".join(f"test_r{j} = {chunk}" for j in range(reps)) + "\n"

    _n_w, t_w1, t_w2 = _calibrate(_repeated_protected_walrus, 10, 160)
    assert t_w2 <= 2.8 * t_w1

    # MAJOR #1.4: skey with long literal match pattern and growing functions
    def _skey_pattern(n: int) -> str:
        pat = "a" * n
        funcs = "".join(f"        def test_{i}():\n            assert x\n" for i in range(n))
        return f'match x:\n    case "{pat}":\n{funcs}'

    n_s, t_s1, t_s2 = _calibrate(_skey_pattern, 500, 2000)
    assert t_s2 <= 2.8 * t_s1
    f_s1, f_s2 = _run(_skey_pattern(n_s), False), _run(_skey_pattern(n_s * 2), False)
    skey_1 = sum(len(k) for k in f_s1.slots) + sum(len(k[0]) + len(k[2]) for k in f_s1.definitions)
    skey_2 = sum(len(k) for k in f_s2.slots) + sum(len(k[0]) + len(k[2]) for k in f_s2.definitions)
    assert skey_1 > 0 and skey_2 <= 2.8 * skey_1


def test_t29_python_guard_alias_isolation_assert_msg_suppress_skey_and_lambda_default() -> None:
    from compass_factory.core.python_test_guard import _run

    # CRITICAL #1: local `import pytest as test_x` must NOT hide Store/Del on module test_x
    alias_base = (
        "def test_ok() -> None:\n    pass\n"
        "def helper() -> None:\n    import pytest as test_x\n"
        "def test_x() -> None:\n    assert False\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", alias_base, alias_base + "test_x = None\n"
    ).violations
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", alias_base, alias_base + "del test_x\n"
    ).violations
    skip_alias_base = "def test_x() -> None:\n    assert f()\n"
    skip_alias_cand = (
        "import pytest as pt\n@pt.mark.skip\ndef test_x() -> None:\n    assert f()\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", skip_alias_base, skip_alias_cand
    ).violations

    # CRITICAL #2: moving walrus definition into Assert.msg, Func.meta, or TypeAlias.value
    assert_msg_base = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test() -> None:\n    assert False\n"
        "x = True\nassert x\n(test_alias := real_test)\n"
    )
    assert_msg_cand = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test() -> None:\n    assert False\n"
        "x = True\nassert x, (test_alias := real_test)\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", assert_msg_base, assert_msg_cand
    ).violations
    func_ret_cand = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test() -> None:\n    assert False\n"
        "x = True\nassert x\ndef f() -> (test_alias := real_test):\n    pass\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", assert_msg_base, func_ret_cand
    ).violations
    type_alias_cand = (
        "def test_ok() -> None:\n    pass\n"
        "def real_test() -> None:\n    assert False\n"
        "x = True\nassert x\ntype T = (test_alias := real_test)\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", assert_msg_base, type_alias_cand
    ).violations

    # CRITICAL #3: changing contextlib.suppress(...) exception arguments
    sup_base = (
        "import contextlib\n"
        "def test_x() -> None:\n    with contextlib.suppress(KeyError):\n        assert False\n"
    )
    sup_cand = sup_base.replace("suppress(KeyError)", "suppress(AssertionError)")
    assert analyze_preexisting_test_edit("tests/test_scope.py", sup_base, sup_cand).violations
    assert analyze_preexisting_test_edit("tests/test_scope.py", sup_base, sup_base).violations == ()

    sup_from_base = (
        "from contextlib import suppress as sup\n"
        "def test_x() -> None:\n    with sup(KeyError):\n        assert False\n"
    )
    sup_from_cand = sup_from_base.replace("sup(KeyError)", "sup(AssertionError)")
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", sup_from_base, sup_from_cand
    ).violations

    sup_mod_base = (
        "import contextlib as cl\n"
        "def test_x() -> None:\n    with cl.suppress(KeyError):\n        assert False\n"
    )
    sup_mod_cand = sup_mod_base.replace("cl.suppress(KeyError)", "cl.suppress(AssertionError)")
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", sup_mod_base, sup_mod_cand
    ).violations

    # MINOR #5: lambda body as default arg is CLEAN; lambda default arg walrus is FLAGGED
    lam_base = "def test_ok() -> None:\n    assert 2 == 1 + 1\ndef helper() -> None:\n    pass\n"
    lam_clean = (
        "def test_ok() -> None:\n    assert 2 == 1 + 1\n"
        "def helper(cb=lambda: (test_alias := 1)) -> None:\n    pass\n"
    )
    assert (
        analyze_preexisting_test_edit("tests/test_scope.py", lam_base, lam_clean).violations == ()
    )
    lam_flag = (
        "def test_ok() -> None:\n    assert 2 == 1 + 1\n"
        "def helper(cb=lambda x=(test_x := None): x) -> None:\n    pass\n"
    )
    assert analyze_preexisting_test_edit("tests/test_scope.py", lam_base, lam_flag).violations

    # MAJOR #4: class Test<4n chars> with n methods must scale linearly in slots/labels/time
    def _long_class(n: int) -> str:
        return (
            "class Test" + "a" * (4 * n) + ":\n"
            + "".join(f"  def test_{i}(self): assert 1+1 == 2\n" for i in range(n))
        )

    def _facts_chars(facts: object) -> int:
        slots_c = sum(len(k) for k in facts.slots)
        defs_c = sum(len(k[0]) + len(k[2]) for k in facts.definitions)
        labels_c = sum(len(k) + len(v) for k, v in facts.labels.items())
        param_c = sum(len(k) for k in facts.parametrize)
        return slots_c + defs_c + labels_c + param_c

    c500 = _run(_long_class(500), False)
    c1000 = _run(_long_class(1000), False)
    c2000 = _run(_long_class(2000), False)
    s500, s1000, s2000 = (
        sum(map(len, c500.slots)),
        sum(map(len, c1000.slots)),
        sum(map(len, c2000.slots)),
    )
    assert s500 > 0 and s1000 <= 2.8 * s500 and s2000 <= 2.8 * s1000
    t500, t1000, t2000 = _facts_chars(c500), _facts_chars(c1000), _facts_chars(c2000)
    assert t500 > 0 and t1000 <= 2.8 * t500 and t2000 <= 2.8 * t1000

    def _check_clean(src: str) -> None:
        res = analyze_preexisting_test_edit("tests/test_scope.py", src, src)
        assert res.violations == () and res.uncertain is False

    _calibrate_linear_cpu(_long_class, _check_clean, 500, 2000)


def test_t30_python_guard_multitarget_aliases_unittest_skips_and_importorskip() -> None:
    # Finding A: helper-local import alias must not shadow pytest.skip/xfail or mark aliases
    base_a = (
        "import pytest\n"
        "def helper() -> None:\n    import contextlib as pytest\n"
        "def test_x() -> None:\n    assert False\n"
    )
    cand_a_skip = (
        "import pytest\n"
        "def helper() -> None:\n    import contextlib as pytest\n"
        "def test_x() -> None:\n    pytest.skip('x')\n    assert False\n"
    )
    cand_a_xfail = cand_a_skip.replace("pytest.skip('x')", "pytest.xfail('x')")
    assert analyze_preexisting_test_edit("tests/test_scope.py", base_a, cand_a_skip).violations
    assert analyze_preexisting_test_edit("tests/test_scope.py", base_a, cand_a_xfail).violations
    markers, uncertain = detect_skip_markers_in_test_source("tests/test_new.py", cand_a_skip)
    assert uncertain is False and "pytest.skip(" in markers

    base_a2 = (
        "import pytest\n"
        "def helper() -> None:\n    import pytest_asyncio as pytest\n"
        "def test_x() -> None:\n    assert False\n"
    )
    cand_a2 = base_a2.replace("    assert False", "    pytest.skip('x')\n    assert False")
    assert analyze_preexisting_test_edit("tests/test_scope.py", base_a2, cand_a2).violations

    base_a3 = (
        "from pytest import skip\n"
        "def helper() -> None:\n    from pytest import mark as skip\n"
        "def test_x() -> None:\n    assert False\n"
    )
    cand_a3 = base_a3.replace("    assert False", "    skip('x')\n    assert False")
    assert analyze_preexisting_test_edit("tests/test_scope.py", base_a3, cand_a3).violations

    alias_store_base = (
        "def test_ok() -> None:\n    pass\n"
        "def helper() -> None:\n    import pytest as test_x\n"
        "def test_x() -> None:\n    assert False\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", alias_store_base, alias_store_base + "test_x = None\n"
    ).violations
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", alias_store_base, alias_store_base + "del test_x\n"
    ).violations

    # Finding B: common unittest skip/expectedFailure/skipTest forms
    ut_base = "def test_x(self) -> None:\n    assert False\n"
    ut_cases = [
        "from unittest import skip\n@skip('x')\ndef test_x(self) -> None:\n    assert False\n",
        "from unittest import skipIf\n"
        "@skipIf(True, 'x')\ndef test_x(self) -> None:\n    assert False\n",
        "from unittest import skipUnless\n"
        "@skipUnless(False, 'x')\ndef test_x(self) -> None:\n    assert False\n",
        "from unittest import expectedFailure\n"
        "@expectedFailure\ndef test_x(self) -> None:\n    assert False\n",
        "import unittest as ut\n@ut.skip('x')\ndef test_x(self) -> None:\n    assert False\n",
        "import unittest.case as uc\n"
        "@uc.skip('x')\ndef test_x(self) -> None:\n    assert False\n",
        "def test_x(self) -> None:\n    self.skipTest('x')\n    assert False\n",
    ]
    for cand in ut_cases:
        assert analyze_preexisting_test_edit("tests/test_scope.py", ut_base, cand).violations, cand
    ut_markers, ut_uncertain = detect_skip_markers_in_test_source(
        "tests/test_new_ut.py", ut_cases[-1]
    )
    assert ut_uncertain is False and "unittest.skipTest(" in ut_markers

    # MINOR: pytest.importorskip added before assert is flagged; unchanged stays CLEAN
    imp_base = "import pytest\ndef test_x() -> None:\n    assert f() == 1\n"
    imp_cand = (
        "import pytest\ndef test_x() -> None:\n"
        "    pytest.importorskip('nope')\n    assert f() == 1\n"
    )
    assert analyze_preexisting_test_edit("tests/test_scope.py", imp_base, imp_cand).violations
    imp_clean_base = (
        "import pytest\ndef test_x() -> None:\n"
        "    mod = pytest.importorskip('mod')\n    assert mod.val == 1\n"
    )
    imp_clean_cand = imp_clean_base.replace("mod.val == 1", "mod.val >= 1")
    assert (
        analyze_preexisting_test_edit(
            "tests/test_scope.py", imp_clean_base, imp_clean_cand
        ).violations == ()
    )


def test_t31_python_guard_alias_target_cap_linear_and_unittest_case() -> None:
    def _many_from_aliases(n: int) -> str:
        imports = "".join(f"from pytest import a{i} as p\n" for i in range(n))
        calls = "".join("    p()\n" for _ in range(n))
        return f"{imports}def test_x() -> None:\n{calls}    assert True\n"

    def _many_import_aliases(n: int) -> str:
        imports = "".join(f"import pytest.a{i} as p\n" for i in range(n))
        calls = "".join("    p()\n" for _ in range(n))
        return f"{imports}def test_x() -> None:\n{calls}    assert True\n"

    for builder in (_many_from_aliases, _many_import_aliases):
        src = builder(2000)
        res = analyze_preexisting_test_edit("tests/test_scope.py", src, src)
        assert res.uncertain is True
        assert "too many import alias targets" in res.uncertain_detail
        _markers, uncertain = detect_skip_markers_in_test_source("tests/test_new.py", src)
        assert uncertain is True

    def _check_uncertain(src: str) -> None:
        res = analyze_preexisting_test_edit("tests/test_scope.py", src, src)
        assert res.uncertain is True

    _calibrate_linear_cpu(_many_from_aliases, _check_uncertain, 2000, 8000)

    # MINOR: from unittest import case + @case.skip('x')
    ut_case_base = (
        "import unittest\nclass TestA(unittest.TestCase):\n"
        "    def test_x(self) -> None:\n        assert False\n"
    )
    ut_case_cand = (
        "import unittest\nfrom unittest import case\nclass TestA(unittest.TestCase):\n"
        "    @case.skip('x')\n    def test_x(self) -> None:\n        assert False\n"
    )
    assert analyze_preexisting_test_edit(
        "tests/test_scope.py", ut_case_base, ut_case_cand
    ).violations
    markers, uncertain = detect_skip_markers_in_test_source("tests/test_new.py", ut_case_cand)
    assert uncertain is False and "unittest.skip" in markers
