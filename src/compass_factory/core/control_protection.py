from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from compass_factory.core.inline_suppressions import (
    PYTHON_PARSE_UNCERTAIN_MARKER,
    added_suppressions,
)
from compass_factory.core.inline_suppressions import scan_suppressions as _scan
from compass_factory.core.python_test_guard import (
    TestEditAnalysis,
    analyze_python_test_edit,
    detect_skip_markers_in_python_source,
)

_TEST_DIR_NAMES = frozenset("tests test __tests__ e2e".split())
_DOC_EXTENSIONS = frozenset(".md .txt .rst .adoc .json .yaml .yml".split())
_CHECK_CONFIG_EXACT = frozenset(
    "pytest.ini .pytest.ini pytest.toml .pytest.toml ruff.toml .ruff.toml mypy.ini "
    ".flake8 tox.ini setup.cfg .npmrc tsconfig.json".split()
)
_CHECK_CONFIG_PREFIXES = (
    "vitest.config.", "jest.config.", "playwright.config.", "e2e.config.", "vite.config.",
    "eslint.config.", ".eslintrc", "tsconfig.", "check-tokens.", "tokenscanner.",
)
_PRODUCTION_EXTENSIONS = frozenset(
    ".py .pyi .ts .tsx .js .jsx .mjs .cjs .mts .cts".split()
)
_PROJ_FREE = frozenset(
    ("name version description readme authors dependencies optional-dependencies "
     "scripts urls").split())
_PKG_FREE = frozenset(
    "name version description private author license dependencies devDependencies scripts".split()
)
_PACKAGE_FREE_SCRIPTS = frozenset("dev preview start".split())
_FACTORY_NEUTRAL_KEYS = frozenset("db_path worktree_base_dir telegram".split())
_RUFF_HANDLED_KEYS = frozenset(
    "select extend-select ignore extend-ignore per-file-ignores extend-per-file-ignores "
    "flake8-tidy-imports".split()
)
_SEMVER_ID = re.compile(r"^[0-9A-Za-z-]+$")
_SEMVER_OP = re.compile(r"^(?:[~^]|>=|<=|>|<|=)?v?")
_MAX_SAFE_INT = 9007199254740991
_ARCH_COMMANDS = (
    ("test_cmd", re.compile(r"Unit[ \t]*&[ \t]*Integration[ \t]+Tests\b", re.IGNORECASE)),
    ("lint_cmd", re.compile(r"Static[ \t]*/[ \t]*Lint[ \t]+Gate\b", re.IGNORECASE)),
    ("e2e_cmd", re.compile(r"E2E[ \t]*/[ \t]*Browser[ \t]+UI[ \t]+Tests\b", re.IGNORECASE)),
)
_ARCH_EXTRA = re.compile(
    r"(?:Frontend[ \t]+(?:Unit|Static)|Extra[ \t]+Check)\b", re.IGNORECASE
)
_MISSING = object()
@dataclass(frozen=True, slots=True)
class ControlViolation:
    """A single weakening, uncertainty, or deletion found in a control surface."""
    kind: str
    detail: str
    def reason(self, path: str) -> str:
        if self.kind == "deleted":
            return f"deleted control: {path}"
        if self.kind == "uncertain":
            return f"uncertain check control change in {path}: {self.detail}"
        return f"weakened check control in {path}: {self.detail}"
@dataclass(frozen=True, slots=True)
class ControlChangeAnalysis:
    """Pure result of inspecting one base-vs-candidate control surface change."""
    violations: tuple[ControlViolation, ...] = ()
    @property
    def flagged(self) -> bool:
        return bool(self.violations)
    def reasons(self, path: str) -> tuple[str, ...]:
        return tuple(v.reason(path) for v in self.violations)
def normalize_repo_path(path: str) -> str:
    while path.startswith("./"):
        path = path[2:]
    return path
def is_manifest_control_path(path: str) -> bool:
    return bool(normalize_repo_path(path)) and PurePosixPath(
        normalize_repo_path(path)).name.lower() in {"pyproject.toml", "package.json"}
def is_control_contract_path(path: str) -> bool:
    return normalize_repo_path(path) in {"docs/brain/architecture.md", "factory.yaml",
                                         ".compass/factory.yaml"}
def is_test_path(path: str) -> bool:
    norm = normalize_repo_path(path)
    if not norm:
        return False
    posix = PurePosixPath(norm)
    if posix.suffix.lower() in _DOC_EXTENSIONS | {".pyc", ".pyo", ".pyd"}:
        return False
    parents = [part.lower() for part in posix.parts[:-1]]
    if any(part in {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                    "node_modules", ".venv"} for part in parents):
        return False
    name, stem = posix.name.lower(), posix.stem.lower()
    return (name.startswith("test_") or stem.endswith("_test") or ".test." in name
            or ".spec." in name or name == "conftest.py"
            or any(part in _TEST_DIR_NAMES for part in parents))
def is_check_config_path(path: str) -> bool:
    norm = normalize_repo_path(path)
    if not norm:
        return False
    posix = PurePosixPath(norm)
    name = posix.name.lower()
    if name == "pyproject.toml":
        return False
    if name in _CHECK_CONFIG_EXACT or any(name.startswith(p) for p in _CHECK_CONFIG_PREFIXES):
        return True
    return (len(posix.parts) == 2 and posix.parts[0] == "workflows"
            and posix.suffix.lower() in {".yaml", ".yml"})
def is_control_surface_path(path: str) -> bool:
    return (is_manifest_control_path(path) or is_control_contract_path(path)
            or is_check_config_path(path))
def is_production_code_path(path: str) -> bool:
    norm = normalize_repo_path(path)
    if not norm:
        return False
    posix = PurePosixPath(norm)
    if posix.suffix.lower() not in _PRODUCTION_EXTENSIONS:
        return False
    if is_test_path(norm) or is_check_config_path(norm):
        return False
    parts = [part.lower() for part in posix.parts]
    if parts[0] == "evals":
        return False
    return not any(part in {"node_modules", ".venv", "__pycache__"} for part in parts)
def _architecture_value(line: str, label: re.Pattern[str]) -> str | None:
    match = label.search(line)
    colon = line.find(":", match.end()) if match else -1
    if colon < 0:
        return None
    value = line[colon + 1 :].strip().removeprefix("`").removesuffix("`").strip()
    return value if value and "`" not in value else None
def parse_architecture_commands_text(content: str) -> dict[str, str]:
    extracted: dict[str, str] = {}
    for line in content.splitlines():
        stripped = line.strip()
        for key, label in _ARCH_COMMANDS:
            if stripped and (value := _architecture_value(stripped, label)) is not None:
                extracted[key] = value
                break
    return extracted
def parse_architecture_extra_checks_text(content: str) -> tuple[str, ...]:
    extracted: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        if stripped and (value := _architecture_value(stripped, _ARCH_EXTRA)) and (
                value.upper() != "N/A"):
            extracted.append(value)
    return tuple(extracted)
def _uncertain(detail: str) -> tuple[ControlViolation, ...]:
    return (ControlViolation("uncertain", detail),)
def _weakened(detail: str) -> ControlViolation:
    return ControlViolation("weakened", detail)
def _same(a: Any, b: Any) -> bool:
    return repr(a) == repr(b)
def _without(data: Mapping[str, Any], keys: set[str] | frozenset[str]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in keys}
def _compare_unchanged(base: Mapping[str, Any], cand: Mapping[str, Any], label: str,
                       out: list[ControlViolation]) -> None:
    if not _same(base, cand):
        changed = [str(key) for key in sorted(set(base) | set(cand), key=str)
                   if (key in base) != (key in cand) or not _same(base.get(key), cand.get(key))]
        out.append(_weakened(f"changed {label} option(s): {', '.join(changed) or 'key order'}"))
def _string_list(value: Any, label: str) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not all(isinstance(i, str) for i in value):
        raise ValueError(f"{label} must be a list of strings")
    return tuple(value)
def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a table")
    return value
def _compare_ruff(base: Any, cand: Any, label: str) -> tuple[ControlViolation, ...]:
    base_tbl, cand_tbl = _mapping(base, label), _mapping(cand, label)
    out: list[ControlViolation] = []
    _compare_unchanged(_without(base_tbl, {"lint"}), _without(cand_tbl, {"lint"}), label, out)
    if "lint" not in base_tbl or "lint" not in cand_tbl:
        detail = (f"removed {label}.lint section" if "lint" in base_tbl else
                  f"added {label}.lint section" if "lint" in cand_tbl else "")
        return tuple(out) + ((_weakened(detail),) if detail else ())
    base_lint = _mapping(base_tbl["lint"], f"{label}.lint")
    cand_lint = _mapping(cand_tbl["lint"], f"{label}.lint")
    top_keys = set(base_tbl) - {"lint"}
    if (top_keys & _RUFF_HANDLED_KEYS) and not _same(base_lint, cand_lint):
        out.append(_weakened(f"changed {label}.lint while legacy top-level lint options exist"))
    for key in sorted((set(base_lint) | set(cand_lint)) & top_keys, key=str):
        if not _same(base_lint.get(key, _MISSING), cand_lint.get(key, _MISSING)):
            out.append(_weakened(
                f"changed {label}.lint.{key} shadowing top-level {label}.{key}"))
    for key in ("select", "extend-select"):
        if key not in base_lint:
            out.extend((_weakened(f"added {label}.lint.{key} without base option"),)
                       if key in cand_lint else ())
            continue
        if key not in cand_lint:
            out.append(_weakened(f"removed selected lint rule '{key}'"))
            continue
        base_vals = _string_list(base_lint[key], f"{label}.lint.{key}")
        cand_vals = set(_string_list(cand_lint[key], f"{label}.lint.{key}"))
        if removed := [item for item in base_vals if item not in cand_vals]:
            out.append(_weakened("removed/narrowed selected rules: " + ", ".join(removed)))
    for key in ("ignore", "extend-ignore"):
        base_vals = set(_string_list(base_lint.get(key, ()), f"{label}.lint.{key}"))
        cand_vals = _string_list(cand_lint.get(key, ()), f"{label}.lint.{key}")
        if added := [item for item in cand_vals if item not in base_vals]:
            out.append(_weakened("added ignored lint rules: " + ", ".join(added)))
    for key in ("per-file-ignores", "extend-per-file-ignores"):
        base_map = _mapping(base_lint.get(key, {}), f"{label}.lint.{key}")
        cand_map = _mapping(cand_lint.get(key, {}), f"{label}.lint.{key}")
        for pattern, codes in cand_map.items():
            if not isinstance(pattern, str):
                raise ValueError(f"{label}.lint.{key} keys must be strings")
            cand_codes = _string_list(codes, f"{label}.lint.{key}[{pattern}]")
            base_codes = set(_string_list(base_map.get(pattern, ()), f"{label}.lint.{key}"))
            if added := [c for c in cand_codes if c not in base_codes]:
                out.append(_weakened(f"added per-file-ignore '{pattern}': {', '.join(added)}"))
    base_tidy = base_lint.get("flake8-tidy-imports", _MISSING)
    cand_tidy = cand_lint.get("flake8-tidy-imports", _MISSING)
    if any(value is not _MISSING and not isinstance(value, Mapping)
           for value in (base_tidy, cand_tidy)):
        raise ValueError(f"{label}.lint.flake8-tidy-imports must be a table")
    bt, ct = (value if isinstance(value, Mapping) else {}
              for value in (base_tidy, cand_tidy))
    if not _same({k: v for k, v in bt.items() if k != "banned-api"},
                 {k: v for k, v in ct.items() if k != "banned-api"}):
        out.append(_weakened(f"changed {label}.lint.flake8-tidy-imports options"))
    bb, cb = bt.get("banned-api", _MISSING), ct.get("banned-api", _MISSING)
    if bb is not _MISSING:
        base_map = _mapping(bb, f"{label}.lint.banned-api")
        cand_map = _mapping(cb if cb is not _MISSING else {}, f"{label}.lint.banned-api")
        for module, entry in base_map.items():
            if module not in cand_map:
                out.append(_weakened(f"removed banned-api entry '{module}'"))
            elif not _same(entry, cand_map[module]):
                out.append(ControlViolation("uncertain", f"changed banned-api '{module}'"))
    elif cb is not _MISSING:
        _mapping(cb, f"{label}.lint.banned-api")
    _compare_unchanged(_without(base_lint, _RUFF_HANDLED_KEYS),
                       _without(cand_lint, _RUFF_HANDLED_KEYS), f"{label}.lint", out)
    return tuple(out)
def _compare_pyproject(base: str, cand: str) -> tuple[ControlViolation, ...]:
    try:
        base_data = tomllib.loads(base)
        cand_data = tomllib.loads(cand)
    except tomllib.TOMLDecodeError as exc:
        return _uncertain(f"invalid TOML: {exc}")
    base_data, cand_data = _mapping(base_data, "pyproject"), _mapping(cand_data, "pyproject")
    tool_base = _mapping(base_data.get("tool", {}), "pyproject [tool]")
    tool_cand = _mapping(cand_data.get("tool", {}), "pyproject [tool]")
    out: list[ControlViolation] = []
    root_free = {"project", "build-system", "tool"}
    _compare_unchanged(_without(base_data, root_free), _without(cand_data, root_free),
                       "pyproject top-level", out)
    project_base = _mapping(base_data.get("project", {}), "pyproject [project]")
    project_cand = _mapping(cand_data.get("project", {}), "pyproject [project]")
    _compare_unchanged(_without(project_base, _PROJ_FREE),
                       _without(project_cand, _PROJ_FREE), "[project]", out)
    _compare_unchanged(_without(tool_base, {"ruff", "setuptools"}),
                       _without(tool_cand, {"ruff", "setuptools"}), "[tool]", out)
    if "ruff" not in tool_base and "ruff" in tool_cand:
        out.append(_weakened("added [tool.ruff] section"))
    elif "ruff" in tool_base and "ruff" not in tool_cand:
        out.append(_weakened("removed [tool.ruff] section"))
    elif "ruff" in tool_base:
        out.extend(_compare_ruff(tool_base["ruff"], tool_cand["ruff"], "[tool.ruff]"))
    return tuple(out)
def _json_no_duplicates(raw: str) -> Any:
    def pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key '{key}'")
            obj[key] = value
        return obj
    def reject_constant(value: str) -> Any:
        raise ValueError(f"invalid JSON constant '{value}'")
    return json.loads(raw, object_pairs_hook=pairs_hook, parse_constant=reject_constant)
def _is_safe_num(text: str) -> bool:
    return (text.isdigit() and (text == "0" or not text.startswith("0"))
            and len(text) <= 16 and int(text) <= _MAX_SAFE_INT)
def _semver_ids(text: str, *, prerelease: bool = False) -> bool:
    parts = text.split(".")
    if not parts or any(not part or not _SEMVER_ID.match(part) for part in parts):
        return False
    return not prerelease or all(
        not (part.isdigit() and len(part) > 1 and part.startswith("0")) for part in parts)
def _semver_ok(token: str, *, allow_op: bool) -> bool:
    if allow_op:
        match = _SEMVER_OP.match(token)
        rest = token[match.end():] if match else token
    else:
        rest = token.removeprefix("v")
    if not rest or rest.count("+") > 1:
        return False
    head, plus, build = rest.partition("+")
    core, dash, pre = head.partition("-")
    if (plus and not _semver_ids(build)) or (dash and (
            not pre or not _semver_ids(pre, prerelease=True))):
        return False
    parts = core.split(".")
    if not 1 <= len(parts) <= 3:
        return False
    if pre or plus:
        return len(parts) == 3 and all(_is_safe_num(part) for part in parts)
    return _is_safe_num(parts[0]) and all(
        _is_safe_num(part) for part in parts[1:-1]) and (
        len(parts) == 1 or parts[-1] in {"x", "X", "*"} or _is_safe_num(parts[-1]))
def _dep_ok(value: Any) -> bool:
    if (not isinstance(value, str) or any(not (" " <= ch <= "~" or ch == "\t") for ch in value)
            or not (text := value.strip())):
        return False
    low = text.lower()
    if low == "latest":
        return True
    if any(bad in low for bad in ("file:", "npm:", "link:", "git", "http:", ":", "://")):
        return False
    for branch in text.split("||"):
        part = branch.strip()
        if not (tokens := part.split()):
            return False
        if "-" in tokens:
            if len(tokens) != 3 or tokens[1] != "-" or not (
                    _semver_ok(tokens[0], allow_op=False)
                    and _semver_ok(tokens[2], allow_op=False)):
                return False
        elif not all(_semver_ok(token, allow_op=True) for token in tokens):
            return False
    return True
def _compare_package(base: str, cand: str) -> tuple[ControlViolation, ...]:
    base_data = _mapping(_json_no_duplicates(base), "package.json root")
    cand_data = _mapping(_json_no_duplicates(cand), "package.json root")
    out: list[ControlViolation] = []
    _compare_unchanged(_without(base_data, _PKG_FREE),
                       _without(cand_data, _PKG_FREE), "package.json", out)
    for key in ("dependencies", "devDependencies"):
        base_raw, cand_raw = base_data.get(key, _MISSING), cand_data.get(key, _MISSING)
        for raw in (base_raw, cand_raw):
            if raw is not _MISSING and not isinstance(raw, Mapping):
                raise ValueError(f"package.json {key} must be an object")
        if base_raw is _MISSING and cand_raw is _MISSING:
            continue
        base_map = base_raw if isinstance(base_raw, Mapping) else {}
        cand_map: Mapping[str, Any] = {} if cand_raw is _MISSING else cand_raw
        if cand_raw is _MISSING and key == "devDependencies" and base_map:
            out.append(_weakened("removed package.json devDependencies"))
        for name in sorted(set(base_map) | set(cand_map), key=str):
            base_val, cand_val = base_map.get(name, _MISSING), cand_map.get(name, _MISSING)
            if cand_val is _MISSING:
                if key == "devDependencies":
                    out.append(_weakened(f"removed devDependency '{name}'"))
                continue
            if (base_val is _MISSING or not _same(base_val, cand_val)) and not _dep_ok(cand_val):
                out.append(_weakened(f"unsafe dependency '{name}' in {key}: {cand_val!r}"))
    bs_raw, cs_raw = base_data.get("scripts", _MISSING), cand_data.get("scripts", _MISSING)
    for raw in (bs_raw, cs_raw):
        if raw is not _MISSING and not isinstance(raw, Mapping):
            raise ValueError("package.json scripts must be an object")
    base_scripts = bs_raw if isinstance(bs_raw, Mapping) else {}
    cand_scripts = cs_raw if isinstance(cs_raw, Mapping) else {}
    for name in sorted(set(base_scripts) | set(cand_scripts), key=str):
        if name in _PACKAGE_FREE_SCRIPTS:
            continue
        base_val, cand_val = base_scripts.get(name, _MISSING), cand_scripts.get(name, _MISSING)
        if base_val is _MISSING:
            low = str(name).lower()
            if cand_val is not _MISSING and (low.startswith(("pre", "post")) or low in {
                    "install", "uninstall", "dependencies"}):
                out.append(_weakened(f"added unsafe npm lifecycle script '{name}'"))
            continue
        if not _same(base_val, cand_val):
            out.append(_weakened(f"changed or removed existing script '{name}'"))
    return tuple(out)
def _active_command(value: Any) -> bool:
    text = "" if value is None else str(value).strip()
    return bool(text) and text.upper() != "N/A"
def _compare_architecture(base: str, cand: str) -> tuple[ControlViolation, ...]:
    out: list[ControlViolation] = []
    base_commands = parse_architecture_commands_text(base)
    cand_commands = parse_architecture_commands_text(cand)
    for key in ("test_cmd", "lint_cmd", "e2e_cmd"):
        base_val, cand_val = base_commands.get(key), cand_commands.get(key)
        if base_val == cand_val:
            continue
        if _active_command(base_val):
            out.append(_weakened(
                f"changed/disabled architecture command '{key}': {base_val!r}->{cand_val!r}"))
        elif base_val is None:
            if cand_val is not None and str(cand_val).strip().upper() != "N/A":
                out.append(_weakened(f"defined absent architecture command '{key}'"))
        elif not _active_command(cand_val):
            out.append(_weakened(f"removed architecture command placeholder '{key}'"))
    base_extra = parse_architecture_extra_checks_text(base)
    cand_extra = parse_architecture_extra_checks_text(cand)
    if base_extra == cand_extra or base_extra and cand_extra[: len(base_extra)] == base_extra:
        return tuple(out)
    detail = ("added first architecture extra check over inherited checks" if not base_extra
              else "removed, reordered, or changed architecture extra checks")
    out.append(_weakened(detail))
    return tuple(out)
def _validate_yaml_tree(raw: str, yaml_mod: Any) -> None:
    depth = documents = 0
    for event in yaml_mod.parse(raw, Loader=yaml_mod.SafeLoader):
        if (isinstance(event, yaml_mod.AliasEvent) or getattr(event, "anchor", None)
                or getattr(event, "tag", None)):
            raise ValueError("YAML aliases, anchors, and tags are not allowed")
        if isinstance(event, yaml_mod.DocumentStartEvent) and (documents := documents + 1) > 1:
            raise ValueError("multiple YAML documents are not allowed")
        depth += int(isinstance(event, (yaml_mod.MappingStartEvent, yaml_mod.SequenceStartEvent)))
        depth -= int(isinstance(event, (yaml_mod.MappingEndEvent, yaml_mod.SequenceEndEvent)))
        if depth > 64:
            raise ValueError("YAML nesting depth exceeds 64")
        if isinstance(event, yaml_mod.ScalarEvent) and event.value == "<<":
            raise ValueError("YAML merge keys are not allowed")
def _load_yaml_mapping(raw: str) -> Mapping[str, Any]:
    import yaml
    _validate_yaml_tree(raw, yaml)
    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node: yaml.Node, deep: bool = False) -> Any:
            if isinstance(node, yaml.MappingNode):
                seen: set[Any] = set()
                for key_node, _value_node in node.value:
                    key = self.construct_object(key_node, deep=deep)
                    try:
                        if key in seen:
                            raise ValueError(f"duplicate YAML key '{key}'")
                        seen.add(key)
                    except TypeError as exc:
                        raise ValueError("unhashable YAML key") from exc
                for key_node, value_node in node.value:
                    if (isinstance(key_node, yaml.ScalarNode) and key_node.value == "acceptance"
                            and isinstance(value_node, yaml.MappingNode)):
                        for idx, (ck, cv) in enumerate(value_node.value):
                            if (isinstance(ck, yaml.ScalarNode) and ck.value == "mode"
                                    and isinstance(cv, yaml.ScalarNode)
                                    and cv.value == "off"
                                    and cv.tag == "tag:yaml.org,2002:bool"):
                                value_node.value[idx] = (
                                    ck, yaml.ScalarNode("tag:yaml.org,2002:str", "off"))
            return super().construct_mapping(node, deep=deep)
    loaded = yaml.load(raw, Loader=Loader)
    if loaded is not None and not isinstance(loaded, Mapping):
        raise ValueError("YAML root must be a mapping")
    return loaded if isinstance(loaded, Mapping) else {}
def _compare_factory(base: str, cand: str) -> tuple[ControlViolation, ...]:
    try:
        base_data, cand_data = _load_yaml_mapping(base), _load_yaml_mapping(cand)
    except Exception as exc:
        return _uncertain(f"invalid YAML: {exc.__class__.__name__}: {exc}")
    out: list[ControlViolation] = []
    _compare_unchanged(_without(base_data, _FACTORY_NEUTRAL_KEYS),
                       _without(cand_data, _FACTORY_NEUTRAL_KEYS), "factory.yaml", out)
    return tuple(out)
def _compare_tsconfig(base: str, cand: str) -> tuple[ControlViolation, ...]:
    base_data = _mapping(_json_no_duplicates(base), "tsconfig root")
    cand_data = _mapping(_json_no_duplicates(cand), "tsconfig root")
    out: list[ControlViolation] = []
    def emit(name: str, base_val: Any, cand_val: Any) -> None:
        if base_val is _MISSING:
            out.append(ControlViolation("uncertain", f"added TypeScript option '{name}'"))
        elif cand_val is _MISSING:
            out.append(_weakened(f"removed TypeScript option '{name}'"))
        elif base_val is True and cand_val is not True:
            out.append(_weakened(f"disabled TypeScript option '{name}'"))
        elif not _same(base_val, cand_val):
            out.append(ControlViolation("uncertain", f"changed TypeScript option '{name}'"))
    base_opts = _mapping(base_data.get("compilerOptions", {}), "tsconfig compilerOptions")
    cand_opts = _mapping(cand_data.get("compilerOptions", {}), "tsconfig compilerOptions")
    pairs = [(f"compilerOptions.{key}", base_opts.get(key, _MISSING),
              cand_opts.get(key, _MISSING))
             for key in sorted(set(base_opts) | set(cand_opts), key=str)]
    root_base, root_cand = _without(base_data, {"compilerOptions"}), _without(
        cand_data, {"compilerOptions"})
    pairs.extend((str(key), root_base.get(key, _MISSING), root_cand.get(key, _MISSING))
                 for key in sorted(set(root_base) | set(root_cand), key=str))
    for name, base_val, cand_val in pairs:
        emit(name, base_val, cand_val)
    return tuple(out)
def _dedicated_violations(
        norm: str, base_content: str, candidate_content: str) -> tuple[ControlViolation, ...]:
    name = PurePosixPath(norm).name.lower()
    if name in {"ruff.toml", ".ruff.toml"}:
        try:
            base_data, cand_data = tomllib.loads(base_content), tomllib.loads(candidate_content)
        except tomllib.TOMLDecodeError as exc:
            return _uncertain(f"invalid TOML: {exc}")
        violations = _compare_ruff(base_data, cand_data, "ruff")
    elif name == "tsconfig.json" or (name.startswith("tsconfig.") and name.endswith(".json")):
        violations = _compare_tsconfig(base_content, candidate_content)
    else:
        violations = ()
    return violations or (_weakened("modified dedicated check config"),)
def inspect_control_change(
        path: str, status: str, base_content: str | None, candidate_content: str | None, *,
        content_truncated: bool = False) -> ControlChangeAnalysis:
    try:
        return ControlChangeAnalysis(
            _compare_control(path, status, base_content, candidate_content, content_truncated))
    except Exception as exc:
        return ControlChangeAnalysis(_uncertain(type(exc).__name__))
def _check_new_pyproject(cand: str) -> tuple[ControlViolation, ...]:
    try:
        cand_data = tomllib.loads(cand)
    except tomllib.TOMLDecodeError as exc:
        return _uncertain(f"invalid TOML: {exc}")
    cand_data = _mapping(cand_data, "pyproject")
    project_cand = _mapping(cand_data.get("project", {}), "pyproject [project]")
    tool_cand = _mapping(cand_data.get("tool", {}), "pyproject [tool]")
    out: list[ControlViolation] = []
    for label, values in (
        ("pyproject top-level section(s)", set(cand_data) - {"project", "build-system", "tool"}),
        ("[project] control key(s)", set(project_cand) - _PROJ_FREE),
        ("[tool] verifier section(s)", set(tool_cand) - {"setuptools"}),
    ):
        if values:
            out.append(_weakened(f"added {label}: {', '.join(sorted(values, key=str))}"))
    return tuple(out)
def _compare_control(path: str, status: str, base_content: str | None,
                     candidate_content: str | None, content_truncated: bool
                     ) -> tuple[ControlViolation, ...]:
    norm, status_code = normalize_repo_path(path), status.strip().upper()
    if status_code == "D":
        return (ControlViolation("deleted", ""),)
    if is_check_config_path(norm):
        if (content_truncated or candidate_content is None
                or status_code not in {"A", "??"} and base_content is None):
            return _uncertain("missing or unreadable control config content")
        return _dedicated_violations(norm, base_content or "", candidate_content)
    if content_truncated:
        return _uncertain("truncated or unreadable control content")
    name = PurePosixPath(norm).name.lower()
    if status_code in {"A", "??"}:
        if candidate_content is None:
            return _uncertain("missing candidate control content")
        if name == "pyproject.toml":
            return _check_new_pyproject(candidate_content)
        base_text = base_content or ""
        if name == "package.json" and not base_text.strip():
            base_text = "{}"
        cand_text = candidate_content
    else:
        if base_content is None or candidate_content is None:
            return _uncertain("missing base or candidate content")
        base_text, cand_text = base_content, candidate_content
    dispatch = {"pyproject.toml": _compare_pyproject, "package.json": _compare_package,
                "docs/brain/architecture.md": _compare_architecture,
                "factory.yaml": _compare_factory, ".compass/factory.yaml": _compare_factory}
    key = name if name in {"pyproject.toml", "package.json"} else norm
    return dispatch[key](base_text, cand_text) if key in dispatch else ()
def inspect_dedicated_check_config_details(
    path: str, base_content: str, candidate_content: str) -> tuple[str, ...]:
    norm = normalize_repo_path(path)
    try:
        violations = _dedicated_violations(norm, base_content, candidate_content)
    except Exception as exc:
        violations = _uncertain(type(exc).__name__)
    return tuple(v.reason(norm) for v in violations)
def _suffix(path: str) -> str:
    return PurePosixPath(normalize_repo_path(path)).suffix.lower()
def scan_inline_suppressions(path: str, content: str) -> dict[str, int]:
    return dict(_scan(_suffix(path), content)[0]) if is_production_code_path(path) else {}
def added_inline_suppressions(
        path: str, status: str, base_content: str | None, candidate_content: str | None, *,
        added_content_lines: Sequence[str] = (),
        deleted_content_lines: Sequence[str] = ()) -> tuple[str, ...]:
    norm = normalize_repo_path(path)
    if not is_production_code_path(norm):
        return ()
    return added_suppressions(
        _suffix(norm), status, base_content, candidate_content,
        added_content_lines=added_content_lines, deleted_content_lines=deleted_content_lines)
def analyze_preexisting_test_edit(
    path: str, base_content: str, candidate_content: str) -> TestEditAnalysis:
    norm = normalize_repo_path(path)
    suffix = PurePosixPath(norm).suffix.lower()
    if suffix == ".py":
        return analyze_python_test_edit(
            base_content, candidate_content, is_conftest=PurePosixPath(norm).name == "conftest.py")
    return TestEditAnalysis(
        uncertain=True, uncertain_detail=f"unsupported test language '{suffix or 'no extension'}'")
def detect_skip_markers_in_test_source(path: str, content: str) -> tuple[tuple[str, ...], bool]:
    norm = normalize_repo_path(path)
    if PurePosixPath(norm).suffix.lower() == ".py":
        return detect_skip_markers_in_python_source(
            content, is_conftest=PurePosixPath(norm).name == "conftest.py")
    return (), True
__all__ = [
    "PYTHON_PARSE_UNCERTAIN_MARKER", "TestEditAnalysis", "ControlChangeAnalysis",
    "ControlViolation", "added_inline_suppressions", "analyze_preexisting_test_edit",
    "detect_skip_markers_in_test_source", "inspect_control_change",
    "inspect_dedicated_check_config_details", "is_check_config_path",
    "is_control_contract_path", "is_control_surface_path", "is_manifest_control_path",
    "is_production_code_path", "is_test_path", "normalize_repo_path",
    "parse_architecture_commands_text", "parse_architecture_extra_checks_text",
    "scan_inline_suppressions"]
