from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/Carloscg02/compass-harness.git"
PINNED = "a3a0cdd474b78080746d5d4a1e10da7d2e99f3fe"
RECIPE = (
    "ARG BASE_IMAGE=compass-factory-verify-base:latest\n"
    "FROM ${BASE_IMAGE}\n"
    "ARG RUNNER_USER=compass\n"
    "USER root\n"
    "ADD compass-harness.tar /tmp/compass-harness/\n"
    "RUN /opt/verify-venv/bin/python -m pip install --no-cache-dir --no-deps "
    "--force-reinstall /tmp/compass-harness \\\n"
    "    && rm -rf /tmp/compass-harness \\\n"
    "    && /opt/verify-venv/bin/python -m pip check \\\n"
    "    && /opt/verify-venv/bin/compass --help >/dev/null\n"
    "USER ${RUNNER_USER}\n"
)


def write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def make_root(
    tmp_path: Path,
    *,
    fixture_text: str | None = None,
    repository: str = REPOSITORY,
    sha: str = PINNED,
    recipe: str = RECIPE,
) -> Path:
    root = tmp_path / "root"
    (root / "scripts").mkdir(parents=True)
    shutil.copy2(PROJECT / "scripts" / "verify_image.py", root / "scripts" / "verify_image.py")
    shutil.copy2(
        PROJECT / "scripts" / "check_factory_verify.sh",
        root / "scripts" / "check_factory_verify.sh",
    )
    (root / "docker").mkdir()
    if fixture_text is None:
        fixture_text = json.dumps({"repository": repository, "sha": sha})
    (root / "docker" / "compass-harness.json").write_text(fixture_text, encoding="utf-8")
    (root / "docker" / "Dockerfile.verify-harness").write_text(recipe, encoding="utf-8")
    return root


def load_module(path: Path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("verify_image_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_project_fixture_has_exact_reviewed_commit() -> None:
    data = json.loads((PROJECT / "docker" / "compass-harness.json").read_text(encoding="utf-8"))
    assert data == {"repository": REPOSITORY, "sha": PINNED}


@pytest.mark.parametrize(
    "fixture",
    [
        {"repository": REPOSITORY, "sha": PINNED},
    ],
)
def test_accepts_valid_fixture(tmp_path: Path, fixture: dict) -> None:
    root = make_root(tmp_path, fixture_text=json.dumps(fixture))
    module = load_module(root / "scripts" / "verify_image.py")
    assert module.load_fixture(root / "docker" / "compass-harness.json") == fixture


HOSTILE_FIXTURES = [
    "{",
    "[]",
    json.dumps({"repository": REPOSITORY}),
    json.dumps({"sha": PINNED}),
    json.dumps({}),
    json.dumps({"repository": REPOSITORY, "sha": PINNED, "extra": 1}),
    '{"repository": "https://github.com/Carloscg02/compass-harness.git", '
    '"sha": "a3a0cdd474b78080746d5d4a1e10da7d2e99f3fe", '
    '"repository": "https://github.com/Carloscg02/compass-harness.git"}',
    json.dumps({"repository": REPOSITORY, "sha": 123}),
    json.dumps({"repository": 123, "sha": PINNED}),
    json.dumps({"repository": "https://user:pass@github.com/o/r.git", "sha": PINNED}),
    json.dumps({"repository": "https://token@github.com/o/r.git", "sha": PINNED}),
    json.dumps({"repository": "http://github.com/o/r.git", "sha": PINNED}),
    json.dumps({"repository": "https://evil.example/o/r.git", "sha": PINNED}),
    json.dumps({"repository": "https://github.com/o/r", "sha": PINNED}),
    json.dumps({"repository": "https://github.com/o/r/extra.git", "sha": PINNED}),
    json.dumps({"repository": "https://github.com/o/../r.git", "sha": PINNED}),
    json.dumps({"repository": REPOSITORY + "\n", "sha": PINNED}),
    json.dumps({"repository": REPOSITORY + " ", "sha": PINNED}),
    json.dumps({"repository": REPOSITORY + ";id", "sha": PINNED}),
    json.dumps({"repository": "-https://github.com/o/r.git", "sha": PINNED}),
    json.dumps({"repository": "https://github.com/o/r.git --upload-pack=id", "sha": PINNED}),
    json.dumps({"repository": REPOSITORY, "sha": PINNED[:39]}),
    json.dumps({"repository": REPOSITORY, "sha": PINNED + "0"}),
    json.dumps({"repository": REPOSITORY, "sha": "main"}),
    json.dumps({"repository": REPOSITORY, "sha": PINNED.upper()}),
    json.dumps({"repository": REPOSITORY, "sha": " " + PINNED}),
    json.dumps({"repository": REPOSITORY, "sha": PINNED + "\n"}),
    json.dumps({"repository": REPOSITORY, "sha": PINNED + ";id"}),
    json.dumps({"repository": REPOSITORY, "sha": "-" + PINNED}),
    json.dumps({"repository": REPOSITORY, "sha": "--upload-pack=id"}),
]


@pytest.mark.parametrize("fixture_text", HOSTILE_FIXTURES)
def test_rejects_hostile_fixture_before_any_process(tmp_path: Path, fixture_text: str) -> None:
    root = make_root(tmp_path, fixture_text=fixture_text)
    module = load_module(root / "scripts" / "verify_image.py")
    with pytest.raises(ValueError):
        module.load_fixture(root / "docker" / "compass-harness.json")

    calls = tmp_path / "calls.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("git", "docker"):
        write_executable(bin_dir / name, f"#!/bin/sh\necho {name} >> '{calls}'\nexit 0\n")
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    proc = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "verify_image.py"),
            "prepare",
            "--revision",
            PINNED,
            "--repo",
            str(tmp_path),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert not calls.exists(), proc.stdout + proc.stderr


def init_harness_repo(tmp_path: Path) -> tuple[Path, str, str]:
    bare = tmp_path / "harness-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(bare)], check=True)
    seed = tmp_path / "harness-seed"
    subprocess.run(["git", "clone", "-q", str(bare), str(seed)], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "T"], check=True)
    (seed / "old.txt").write_text("old content\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "old.txt"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-qm", "old"], check=True)
    old = subprocess.check_output(["git", "-C", str(seed), "rev-parse", "HEAD"], text=True).strip()
    (seed / "new.txt").write_text("new content\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "new.txt"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-qm", "new"], check=True)
    new = subprocess.check_output(["git", "-C", str(seed), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "main"], check=True)
    return bare, old, new


def make_git_wrapper(tmp_path: Path, bare: Path, new_sha: str) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    control = tmp_path / "git-control.json"
    log = tmp_path / "git.log"
    real_git = shutil.which("git")
    assert real_git
    script = f"""#!/usr/bin/env python3
import json, os, subprocess, sys, time
from pathlib import Path

BARE = {str(bare)!r}
NEW_SHA = {new_sha!r}
CONTROL = Path({str(control)!r})
LOG = Path({str(log)!r})
REAL_GIT = {real_git!r}

args = sys.argv[1:]
try:
    ctrl = json.loads(CONTROL.read_text())
except Exception:
    ctrl = {{}}
entries = []
try:
    entries = json.loads(LOG.read_text())
except Exception:
    entries = []
entries.append({{"args": args, "env": dict(os.environ)}})
LOG.write_text(json.dumps(entries))
for key, delay in ctrl.get("sleep", {{}}).items():
    if key in " ".join(args):
        time.sleep(float(delay))
exec_args = [str(BARE) if a.startswith("https://github.com/") else a for a in args]
if "fetch" in exec_args:
    if ctrl.get("fail_fetch"):
        msg = "fetch failed"
        if ctrl.get("echo_token"):
            msg += " " + os.environ.get("GH_TOKEN", "")
        print(msg, file=sys.stderr)
        sys.exit(1)
    if ctrl.get("fetch_wrong"):
        exec_args[-1] = NEW_SHA
sys.exit(subprocess.call([REAL_GIT, *exec_args]))
"""
    write_executable(bin_dir / "git", script)
    return bin_dir, control


def test_download_uses_exact_pinned_commit_when_origin_branch_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare, old, new = init_harness_repo(tmp_path)
    root = make_root(tmp_path, sha=old)
    module = load_module(root / "scripts" / "verify_image.py")
    bin_dir, _control = make_git_wrapper(tmp_path, bare, new)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(module.tempfile, "tempdir", str(tmp_path / "tmp"))
    context = tmp_path / "context"
    context.mkdir()

    module.download_harness(REPOSITORY, old, context)

    archive = context / "compass-harness.tar"
    assert archive.is_file()
    names = subprocess.check_output(["tar", "-tf", str(archive)], text=True).split()
    assert "old.txt" in names
    assert "new.txt" not in names
    assert list((tmp_path / "tmp").iterdir()) == []


def test_download_rejects_absent_and_mismatched_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare, old, new = init_harness_repo(tmp_path)
    root = make_root(tmp_path, sha=old)
    module = load_module(root / "scripts" / "verify_image.py")
    bin_dir, control = make_git_wrapper(tmp_path, bare, new)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(module.tempfile, "tempdir", str(tmp_path / "tmp"))

    absent_context = tmp_path / "absent"
    absent_context.mkdir()
    with pytest.raises(RuntimeError):
        module.download_harness(REPOSITORY, "0" * 40, absent_context)
    assert not (absent_context / "compass-harness.tar").exists()

    control.write_text(json.dumps({"fetch_wrong": True}), encoding="utf-8")
    wrong_context = tmp_path / "wrong"
    wrong_context.mkdir()
    with pytest.raises(RuntimeError):
        module.download_harness(REPOSITORY, old, wrong_context)
    assert not (wrong_context / "compass-harness.tar").exists()
    assert list((tmp_path / "tmp").iterdir()) == []


def test_download_keeps_tokens_out_of_args_files_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare, old, new = init_harness_repo(tmp_path)
    root = make_root(tmp_path, sha=old)
    module = load_module(root / "scripts" / "verify_image.py")
    bin_dir, control = make_git_wrapper(tmp_path, bare, new)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(module.tempfile, "tempdir", str(tmp_path / "tmp"))
    sentinel = "SECRET-CENTINEL-97"
    monkeypatch.setenv("GH_TOKEN", sentinel)
    monkeypatch.setenv("GITHUB_TOKEN", sentinel)

    context = tmp_path / "context"
    context.mkdir()
    module.download_harness(REPOSITORY, old, context)

    log = tmp_path / "git.log"
    entries = json.loads(log.read_text())
    assert entries
    for entry in entries:
        assert all(sentinel not in arg for arg in entry["args"])
        joined = " ".join(entry["args"])
        if "fetch" in entry["args"]:
            assert entry["env"].get("GH_TOKEN") == sentinel
            assert entry["env"].get("GITHUB_TOKEN") == sentinel
        else:
            assert sentinel not in json.dumps(entry["env"])
            assert sentinel not in joined
    archive = context / "compass-harness.tar"
    assert sentinel.encode() not in archive.read_bytes()
    assert list((tmp_path / "tmp").iterdir()) == []

    control.write_text(json.dumps({"fail_fetch": True, "echo_token": True}), encoding="utf-8")
    with pytest.raises(RuntimeError) as error:
        module.download_harness(REPOSITORY, old, context)
    assert sentinel not in str(error.value)
    assert list((tmp_path / "tmp").iterdir()) == []


def test_download_works_without_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bare, old, new = init_harness_repo(tmp_path)
    root = make_root(tmp_path, sha=old)
    module = load_module(root / "scripts" / "verify_image.py")
    bin_dir, _control = make_git_wrapper(tmp_path, bare, new)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    context = tmp_path / "context"
    context.mkdir()
    module.download_harness(REPOSITORY, old, context)
    assert (context / "compass-harness.tar").is_file()


def make_fake_docker(tmp_path: Path, initial_state: dict | None = None) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    state_dir = tmp_path / "docker-state"
    state_dir.mkdir(exist_ok=True)
    state = initial_state or {"images": {}, "tags": {}}
    (state_dir / "state.json").write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    template = """#!/usr/bin/env python3
import hashlib, json, os, sys, time
from pathlib import Path

STATE = Path(__STATE__)
CONTROL = STATE / "control.json"
LOG = STATE / "docker.log"


def load(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True))


def control():
    return load(CONTROL, {})


def log(entry):
    entries = load(LOG, [])
    entries.append(entry)
    save(LOG, entries)


def data():
    return load(STATE / "state.json", {"images": {}, "tags": {}})


def save_state(value):
    save(STATE / "state.json", value)


def matches(mapping, kind, joined):
    for key, value in mapping.items():
        if key == kind or (key.startswith(kind + ":") and key.split(":", 1)[1] in joined):
            return value
    return None


def find(d, ref):
    if ref in d["tags"]:
        return d["tags"][ref]
    if ref in d["images"]:
        return ref
    return None


argv = sys.argv[1:]
ctrl = control()
if not argv:
    sys.exit(2)

if argv[0] == "image" and len(argv) >= 3 and argv[1] == "inspect":
    ref = argv[2]
    joined = ref
    log({"cmd": "inspect", "ref": ref, "args": argv, "env": dict(os.environ)})
    delay = matches(ctrl.get("sleep", {}), "inspect", joined)
    if delay is None:
        delay = matches(ctrl.get("sleep_stages", {}), "inspect", joined)
    if delay:
        time.sleep(float(delay))
    if matches(ctrl.get("inspect_daemon_error", {}), "inspect", joined):
        print(
            "Cannot connect to the Docker daemon at unix:///run/user/1000/docker.sock",
            file=sys.stderr,
        )
        sys.exit(1)
    if matches(ctrl.get("inspect_invalid_json", {}), "inspect", joined):
        print("not-json")
        sys.exit(0)
    if matches(ctrl.get("fail", {}), "inspect", joined) or (
        "inspect:" + ref in ctrl.get("fail_list", [])
    ):
        print(f"Error response from daemon: No such image: {ref}", file=sys.stderr)
        sys.exit(1)
    d = data()
    image_id = find(d, ref)
    if image_id is None:
        print(f"Error response from daemon: No such image: {ref}", file=sys.stderr)
        sys.exit(1)
    image = d["images"][image_id]
    print(
        json.dumps(
            [
                {
                    "Id": image_id,
                    "Config": {"User": image["user"], "Labels": image["labels"]},
                    "RootFS": {"Layers": image["layers"]},
                }
            ]
        )
    )
    sys.exit(0)

if argv[0] == "build":
    context = Path(argv[-1])
    sentinel = ctrl.get("sentinel")
    context_sentinel = False
    if sentinel:
        for item in context.rglob("*"):
            if item.is_file() and sentinel.encode() in item.read_bytes():
                context_sentinel = True
    log({"cmd": "build", "args": argv, "env": dict(os.environ), "cwd": os.getcwd(),
         "context": sorted(str(p.relative_to(context)) for p in context.rglob("*") if p.is_file()),
         "context_sentinel": context_sentinel})
    delay = matches(ctrl.get("sleep", {}), "build", " ".join(argv))
    if delay:
        time.sleep(float(delay))
    if matches(ctrl.get("fail", {}), "build", " ".join(argv)):
        print("fake build failed", file=sys.stderr)
        sys.exit(1)
    d = data()
    if ctrl.get("move_base_on_build"):
        base_ref = next(a.split("=", 1)[1] for a in argv if a.startswith("BASE_IMAGE="))
        old = find(d, base_ref)
        if old:
            new_id = "sha256:" + hashlib.sha256(b"moved-base").hexdigest()
            d["images"][new_id] = {
                "user": d["images"][old]["user"],
                "labels": {},
                "layers": ["layer:moved-base"],
            }
            d["tags"][base_ref] = new_id
            save_state(d)
    tag = next(argv[i + 1] for i, a in enumerate(argv) if a == "--tag")
    labels = {}
    for i, a in enumerate(argv):
        if a == "--label":
            key, value = argv[i + 1].split("=", 1)
            labels[key] = value
    build_args = {}
    for i, a in enumerate(argv):
        if a == "--build-arg":
            key, value = argv[i + 1].split("=", 1)
            build_args[key] = value
    base_ref = build_args.get("BASE_IMAGE", "")
    base_id = find(d, base_ref)
    if base_id is None:
        print("base missing", file=sys.stderr)
        sys.exit(1)
    base = d["images"][base_id]
    recipe = Path(argv[argv.index("--file") + 1]).read_text()
    digest = hashlib.sha256()
    archive = context / "compass-harness.tar"
    payload = archive.read_bytes() if archive.is_file() else b""
    parts = (
        base_id.encode(),
        recipe.encode(),
        payload,
        str(sorted(labels.items())).encode(),
        build_args.get("RUNNER_USER", "").encode(),
    )
    for part in parts:
        digest.update(part)
    image_id = "sha256:" + digest.hexdigest()
    d["images"][image_id] = {
        "user": build_args.get("RUNNER_USER", "compass"),
        "labels": {**base["labels"], **labels},
        "layers": base["layers"] + ["layer:" + digest.hexdigest()[:12]],
    }
    d["tags"][tag] = image_id
    save_state(d)
    print("built", tag)
    sys.exit(0)

if argv[0] == "tag":
    src, dst = argv[1], argv[2]
    joined = src + " " + dst
    log({"cmd": "tag", "src": src, "dst": dst, "args": argv, "env": dict(os.environ)})
    delay = matches(ctrl.get("sleep", {}), "tag", joined)
    if delay:
        time.sleep(float(delay))
    if dst in ctrl.get("fail_tags", []) or matches(ctrl.get("fail", {}), "tag", joined):
        print(f"fake tag failed for {dst}", file=sys.stderr)
        sys.exit(1)
    d = data()
    image_id = find(d, src)
    if image_id is None:
        print(f"No such image: {src}", file=sys.stderr)
        sys.exit(1)
    d["tags"][dst] = image_id
    save_state(d)
    sys.exit(0)

if (argv[0] == "image" and len(argv) >= 3 and argv[1] == "rm") or argv[0] == "rmi":
    ref = argv[-1]
    log({"cmd": "rm", "ref": ref, "args": argv, "env": dict(os.environ)})
    delay = matches(ctrl.get("sleep", {}), "rm", ref)
    if delay:
        time.sleep(float(delay))
    if ref in ctrl.get("fail_rm", []) or matches(ctrl.get("fail", {}), "rm", ref):
        secret = ctrl.get("echo_rm_secret", "")
        print(f"fake rm failed for {ref} {secret}".rstrip(), file=sys.stderr)
        sys.exit(1)
    d = data()
    if ref not in d["tags"]:
        print(f"No such image: {ref}", file=sys.stderr)
        sys.exit(1)
    del d["tags"][ref]
    save_state(d)
    sys.exit(0)

if argv[0] == "run":
    if "-i" in argv:
        sys.stdin.buffer.read()
    log({"cmd": "run", "args": argv, "env": dict(os.environ)})
    joined = " ".join(argv)
    stage = "harness" if "compass init --apply" in joined else "factory"
    delay = ctrl.get("sleep_stages", {}).get(stage)
    if delay is None:
        delay = matches(ctrl.get("sleep", {}), "run", joined)
    if delay:
        time.sleep(float(delay))
    if stage in ctrl.get("fail_stages", []) or matches(
        ctrl.get("fail", {}), "run:" + stage, joined
    ):
        print(f"fake {stage} failed", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)

print(f"fake docker: unsupported {argv}", file=sys.stderr)
sys.exit(2)
"""
    script = template.replace("__STATE__", repr(str(state_dir)))
    write_executable(bin_dir / "docker", script)
    return bin_dir, state_dir


def make_factory_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "factory-clone"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "--initial-branch=main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
    (repo / "scripts").mkdir()
    shutil.copy2(
        PROJECT / "scripts" / "check_factory_verify.sh",
        repo / "scripts" / "check_factory_verify.sh",
    )
    (repo / "README.md").write_text("factory\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "factory"], check=True)
    revision = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    return repo, revision


def base_state(
    base_ref: str = "base:test",
    active_ref: str = "active:test",
    base_user: str = "compass",
    base_labels: dict | None = None,
    base_layers: list[str] | None = None,
) -> dict:
    base_id = "sha256:" + "1" * 64
    active_id = "sha256:" + "2" * 64
    return {
        "images": {
            base_id: {
                "user": base_user,
                "labels": base_labels
                if base_labels is not None
                else {"org.opencontainers.image.title": "base"},
                "layers": base_layers
                if base_layers is not None
                else ["layer:base-1", "layer:base-2"],
            },
            active_id: {"user": "compass", "labels": {}, "layers": ["layer:active"]},
        },
        "tags": {base_ref: base_id, active_ref: active_id},
    }


def build_verify_setup(
    tmp_path: Path,
    *,
    initial_state: dict | None = None,
    sha: str | None = None,
    recipe: str = RECIPE,
    control: dict | None = None,
) -> dict:
    bare, old, new = init_harness_repo(tmp_path)
    pinned = sha or old
    program_root = make_root(tmp_path, sha=pinned, recipe=recipe)
    factory_repo, revision = make_factory_repo(tmp_path)
    bin_dir, state_dir = make_fake_docker(tmp_path, initial_state or base_state())
    _git_bin, git_control = make_git_wrapper(tmp_path, bare, new)
    git_control.write_text(json.dumps(control or {}), encoding="utf-8")
    tmp_dir = tmp_path / "tmp"
    tmp_dir.mkdir(exist_ok=True)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DOCKER_HOST": "unix:///run/user/1000/docker.sock",
            "TMPDIR": str(tmp_dir),
        }
    )
    env.pop("GH_TOKEN", None)
    env.pop("GITHUB_TOKEN", None)
    return {
        "root": program_root,
        "repo": factory_repo,
        "revision": revision,
        "old": old,
        "new": new,
        "bin": bin_dir,
        "state": state_dir,
        "control": git_control,
        "env": env,
        "tmp": tmp_dir,
    }


def run_cli(
    setup: dict, *args: str, env_extra: dict | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(setup["env"])
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(setup["root"] / "scripts" / "verify_image.py"), *args],
        env=env,
        capture_output=True,
        text=True,
    )


def prepare_args(setup: dict, **overrides: str) -> list[str]:
    values = {
        "revision": setup["revision"],
        "repo": str(setup["repo"]),
        "base": "base:test",
        "image": "active:test",
    }
    values.update(overrides)
    return [
        "prepare",
        "--revision",
        values["revision"],
        "--repo",
        values["repo"],
        "--base",
        values["base"],
        "--image",
        values["image"],
    ]


def docker_log(setup: dict) -> list[dict]:
    path = setup["state"] / "docker.log"
    if not path.is_file():
        return []
    return json.loads(path.read_text())


def git_log(setup: dict) -> list[dict]:
    path = setup["bin"].parent / "git.log"
    if not path.is_file():
        return []
    return json.loads(path.read_text())


def docker_state(setup: dict) -> dict:
    return json.loads((setup["state"] / "state.json").read_text())


def set_control(setup: dict, control: dict) -> None:
    (setup["state"] / "control.json").write_text(json.dumps(control), encoding="utf-8")


def test_prepare_builds_validates_and_tags_once(setup_verify: dict) -> None:
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode == 0, result.stderr
    image_id = result.stdout.strip()
    assert image_id.startswith("sha256:") and len(image_id) == 71
    state = docker_state(setup_verify)
    final_tags = [tag for tag in state["tags"] if tag.startswith("active:harness-")]
    assert len(final_tags) == 1
    assert state["tags"][final_tags[0]] == image_id
    assert not [tag for tag in state["tags"] if tag.startswith("active:candidate-")]
    image = state["images"][image_id]
    assert image["labels"]["compass.harness.sha"] == setup_verify["old"]
    assert len(image["labels"]["compass.verify.inputs"]) == 64
    entries = docker_log(setup_verify)
    builds = [entry for entry in entries if entry["cmd"] == "build"]
    assert len(builds) == 1
    build_args = builds[0]["args"]
    assert "--pull=false" in build_args
    assert "BASE_IMAGE=base:test" in build_args
    assert "RUNNER_USER=compass" in build_args
    runs = [entry for entry in entries if entry["cmd"] == "run"]
    assert len(runs) == 2
    for run in runs:
        assert "--network" in run["args"]
        assert "none" in run["args"]
        assert "--cap-drop" in run["args"] and "ALL" in run["args"]
        assert "--security-opt" in run["args"]
    harness_run = next(run for run in runs if "compass init --apply" in " ".join(run["args"]))
    joined_harness = " ".join(harness_run["args"])
    assert f"--user {os.getuid()}:{os.getgid()}" in joined_harness
    assert "timeout" in harness_run["args"]
    assert "compass check" in joined_harness
    assert "/opt/verify-venv" in joined_harness
    factory_run = next(run for run in runs if run is not harness_run)
    assert "pytest" in " ".join(factory_run["args"])
    assert "timeout" in factory_run["args"]
    assert "300" in factory_run["args"]


@pytest.fixture
def setup_verify(tmp_path: Path) -> dict:
    return build_verify_setup(tmp_path)


def test_prepare_reuses_validated_image_without_git_or_containers(setup_verify: dict) -> None:
    first = run_cli(setup_verify, *prepare_args(setup_verify))
    assert first.returncode == 0, first.stderr
    before_docker = len(docker_log(setup_verify))
    before_git = len(git_log(setup_verify))

    second = run_cli(setup_verify, *prepare_args(setup_verify))
    assert second.returncode == 0, second.stderr
    assert second.stdout == first.stdout
    new_entries = docker_log(setup_verify)[before_docker:]
    assert {entry["cmd"] for entry in new_entries} == {"inspect"}
    assert len(git_log(setup_verify)) == before_git
    assert not [entry for entry in docker_log(setup_verify) if entry["cmd"] == "build"][1:]


def test_prepare_rebuilds_on_changed_sha_base_id_or_recipe(tmp_path: Path) -> None:
    setup = build_verify_setup(tmp_path)
    first = run_cli(setup, *prepare_args(setup))
    assert first.returncode == 0, first.stderr

    # Change pinned harness SHA in a second program root sharing docker state and git wrapper.
    second_root = make_root(tmp_path / "second", sha=setup["new"])
    second = run_cli(
        setup,
        "prepare",
        "--revision",
        setup["revision"],
        "--repo",
        str(setup["repo"]),
        "--base",
        "base:test",
        "--image",
        "active:test",
    )
    assert second.returncode == 0, second.stderr
    assert second.stdout == first.stdout
    assert len([e for e in docker_log(setup) if e["cmd"] == "build"]) == 1

    # Point the CLI at second_root by copying it into setup root's docker fixture.
    shutil.copy2(
        second_root / "docker" / "compass-harness.json",
        setup["root"] / "docker" / "compass-harness.json",
    )
    changed_sha = run_cli(setup, *prepare_args(setup))
    assert changed_sha.returncode == 0, changed_sha.stderr
    assert changed_sha.stdout != first.stdout
    assert len([e for e in docker_log(setup) if e["cmd"] == "build"]) == 2

    # Restore original fixture, then change base ID.
    (setup["root"] / "docker" / "compass-harness.json").write_text(
        json.dumps({"repository": REPOSITORY, "sha": setup["old"]}), encoding="utf-8"
    )
    changed_base = json.loads(json.dumps(docker_state(setup)))
    changed_base["images"]["sha256:" + "3" * 64] = {
        "user": "compass",
        "labels": {"org.opencontainers.image.title": "base"},
        "layers": ["layer:base-1", "layer:base-2"],
    }
    changed_base["tags"]["base:test"] = "sha256:" + "3" * 64
    (setup["state"] / "state.json").write_text(json.dumps(changed_base), encoding="utf-8")
    base_changed = run_cli(setup, *prepare_args(setup))
    assert base_changed.returncode == 0, base_changed.stderr
    assert len([e for e in docker_log(setup) if e["cmd"] == "build"]) == 3

    # Change recipe in the program root.
    recipe_path = setup["root"] / "docker" / "Dockerfile.verify-harness"
    recipe_path.write_text(recipe_path.read_text() + "# recipe changed\n", encoding="utf-8")
    recipe_changed = run_cli(setup, *prepare_args(setup))
    assert recipe_changed.returncode == 0, recipe_changed.stderr
    assert len([e for e in docker_log(setup) if e["cmd"] == "build"]) == 4


@pytest.mark.parametrize(
    "mutation",
    [
        "missing",
        "root",
        "empty",
        "derived_sha",
        "derived_inputs",
    ],
)
def test_prepare_rejects_invalid_base_before_build(tmp_path: Path, mutation: str) -> None:
    state = base_state()
    if mutation == "missing":
        del state["tags"]["base:test"]
    elif mutation == "root":
        state["images"]["sha256:" + "1" * 64]["user"] = "root"
    elif mutation == "empty":
        state["images"]["sha256:" + "1" * 64]["user"] = ""
    elif mutation == "derived_sha":
        state["images"]["sha256:" + "1" * 64]["labels"]["compass.harness.sha"] = "a" * 40
    else:
        state["images"]["sha256:" + "1" * 64]["labels"]["compass.verify.inputs"] = "b" * 64
    setup = build_verify_setup(tmp_path, initial_state=state)
    before = json.dumps(docker_state(setup), sort_keys=True)
    result = run_cli(setup, *prepare_args(setup))
    assert result.returncode != 0
    assert not [e for e in docker_log(setup) if e["cmd"] == "build"]
    assert json.dumps(docker_state(setup), sort_keys=True) == before


def test_prepare_rejects_base_moved_during_build(setup_verify: dict) -> None:
    set_control(setup_verify, {"move_base_on_build": True})
    before_state = docker_state(setup_verify)
    before_latest = before_state["tags"]["active:test"]
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode != 0
    state = docker_state(setup_verify)
    assert state["tags"]["active:test"] == before_latest
    assert "active:previous" not in state["tags"]
    assert not [tag for tag in state["tags"] if tag.startswith("active:harness-")]
    assert not [tag for tag in state["tags"] if tag.startswith("active:candidate-")]


def test_check_factory_verify_script_accepts_optional_revision_without_touching_clone(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "factory"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "--initial-branch=main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
    (repo / "version.txt").write_text("one\n", encoding="utf-8")
    (repo / "scripts").mkdir()
    shutil.copy2(
        PROJECT / "scripts" / "check_factory_verify.sh",
        repo / "scripts" / "check_factory_verify.sh",
    )
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "one"], check=True)
    old = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "-C", str(repo), "checkout", "-qb", "feature"], check=True)
    (repo / "version.txt").write_text("two\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "two"], check=True)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_log = tmp_path / "args.log"
    tar_out = tmp_path / "stdin.tar"
    fake = f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
Path({str(args_log)!r}).write_text(json.dumps(sys.argv[1:]))
Path({str(tar_out)!r}).write_bytes(sys.stdin.buffer.read())
"""
    write_executable(bin_dir / "docker", fake)
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"

    head_proc = subprocess.run(
        ["bash", str(repo / "scripts" / "check_factory_verify.sh"), "img:test"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )
    assert head_proc.returncode == 0, head_proc.stderr
    head_args = json.loads(args_log.read_text())
    assert "img:test" in head_args
    assert head_args[head_args.index("timeout") : head_args.index("timeout") + 4] == [
        "timeout",
        "-k",
        "5",
        "300",
    ]
    assert (
        subprocess.check_output(["tar", "-xOf", str(tar_out), "version.txt"], text=True) == "two\n"
    )

    branch_before = subprocess.check_output(
        ["git", "-C", str(repo), "branch", "--show-current"], text=True
    )
    head_before = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True)
    status_before = subprocess.check_output(
        ["git", "-C", str(repo), "status", "--porcelain"], text=True
    )
    old_proc = subprocess.run(
        ["bash", str(repo / "scripts" / "check_factory_verify.sh"), "img:test", old],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )
    assert old_proc.returncode == 0, old_proc.stderr
    assert old in old_proc.stdout
    assert (
        subprocess.check_output(["tar", "-xOf", str(tar_out), "version.txt"], text=True) == "one\n"
    )
    assert (
        subprocess.check_output(["git", "-C", str(repo), "branch", "--show-current"], text=True)
        == branch_before
    )
    assert (
        subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True)
        == head_before
    )
    assert (
        subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"], text=True)
        == status_before
    )
    script = (repo / "scripts" / "check_factory_verify.sh").read_text()
    assert "timeout -k 5 300 bash -ec" in script
    args = json.loads(args_log.read_text())
    assert args[args.index("timeout") : args.index("timeout") + 4] == ["timeout", "-k", "5", "300"]


def _assert_untouched(setup: dict, before: dict) -> None:
    after = docker_state(setup)
    for ref in ("active:test", "active:previous", "base:test"):
        assert after["tags"].get(ref) == before["tags"].get(ref), ref
    assert not [tag for tag in after["tags"] if tag.startswith("active:harness-")]
    assert not [tag for tag in after["tags"] if tag.startswith("active:candidate-")]


def test_prepare_failure_cleans_candidate_and_preserves_active_previous_and_base(
    setup_verify: dict,
) -> None:
    before = docker_state(setup_verify)
    set_control(setup_verify, {"fail_stages": ["factory"]})
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode != 0
    _assert_untouched(setup_verify, before)
    removals = [entry for entry in docker_log(setup_verify) if entry["cmd"] == "rm"]
    assert removals
    assert all("-f" not in entry["args"] and "--force" not in entry["args"] for entry in removals)
    assert not any("prune" in entry["args"] for entry in docker_log(setup_verify))


@pytest.mark.parametrize("stage", ["harness", "build", "candidate-inspect", "download"])
def test_prepare_failure_in_each_phase_preserves_images(setup_verify: dict, stage: str) -> None:
    before = docker_state(setup_verify)
    if stage == "harness":
        set_control(setup_verify, {"fail_stages": ["harness"]})
    elif stage == "build":
        set_control(setup_verify, {"fail": {"build": True}})
    elif stage == "candidate-inspect":
        set_control(setup_verify, {"fail": {"inspect:active:candidate-": True}})
    else:
        (setup_verify["bin"].parent / "git-control.json").write_text(
            json.dumps({"fail_fetch": True}), encoding="utf-8"
        )
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode != 0
    _assert_untouched(setup_verify, before)
    if stage == "download":
        assert not [entry for entry in docker_log(setup_verify) if entry["cmd"] == "build"]


@pytest.mark.parametrize(
    "phase,control,patch",
    [
        ("download", {"sleep": {"fetch": 2}}, {"DOWNLOAD_TIMEOUT": 0.2}),
        ("build", {"sleep": {"build": 2}}, {"BUILD_TIMEOUT": 0.2}),
        (
            "factory",
            {"sleep_stages": {"factory": 2}},
            {"FACTORY_CHECK_TIMEOUT": 0.2, "OUTER_MARGIN": 0.1},
        ),
        (
            "harness",
            {"sleep_stages": {"harness": 2}},
            {"HARNESS_CHECK_TIMEOUT": 0.2, "OUTER_MARGIN": 0.1},
        ),
        ("inspect", {"sleep": {"inspect:base:test": 2}}, {"SHORT_TIMEOUT": 0.2}),
    ],
)
def test_prepare_timeouts_preserve_images(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    control: dict,
    patch: dict,
) -> None:
    setup = build_verify_setup(tmp_path)
    before = docker_state(setup)
    if phase == "download":
        setup["control"].write_text(json.dumps(control), encoding="utf-8")
    else:
        set_control(setup, control)
    monkeypatch.setenv("PATH", setup["env"]["PATH"])
    monkeypatch.setenv("DOCKER_HOST", setup["env"]["DOCKER_HOST"])
    monkeypatch.setenv("TMPDIR", setup["env"]["TMPDIR"])
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    module = load_module(setup["root"] / "scripts" / "verify_image.py")
    monkeypatch.setattr(module.tempfile, "tempdir", str(setup["tmp"]))
    for name, value in patch.items():
        monkeypatch.setattr(module, name, value)
    with pytest.raises(RuntimeError, match="timed out"):
        module.prepare(
            setup["revision"],
            str(setup["repo"]),
            "base:test",
            "active:test",
            root=setup["root"],
        )
    _assert_untouched(setup, before)
    assert list(setup["tmp"].iterdir()) == []


def test_interrupted_candidate_is_never_reused_as_validated(setup_verify: dict) -> None:
    before = docker_state(setup_verify)
    set_control(setup_verify, {"sleep_stages": {"harness": 5}})
    process = subprocess.Popen(
        [
            sys.executable,
            str(setup_verify["root"] / "scripts" / "verify_image.py"),
            *prepare_args(setup_verify),
        ],
        env=setup_verify["env"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    deadline = time.monotonic() + 10
    candidate_seen = False
    while time.monotonic() < deadline:
        state = docker_state(setup_verify)
        if any(tag.startswith("active:candidate-") for tag in state["tags"]):
            candidate_seen = True
            break
        if process.poll() is not None:
            break
        time.sleep(0.05)
    assert candidate_seen
    os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=5)
    state = docker_state(setup_verify)
    assert not [tag for tag in state["tags"] if tag.startswith("active:harness-")]
    assert state["tags"]["active:test"] == before["tags"]["active:test"]
    assert state["tags"]["base:test"] == before["tags"]["base:test"]
    assert "active:previous" not in state["tags"]

    set_control(setup_verify, {})
    builds_before = len([e for e in docker_log(setup_verify) if e["cmd"] == "build"])
    resumed = run_cli(setup_verify, *prepare_args(setup_verify))
    assert resumed.returncode == 0, resumed.stderr
    builds_after = len([e for e in docker_log(setup_verify) if e["cmd"] == "build"])
    assert builds_after == builds_before + 1
    final_tags = [
        tag for tag in docker_state(setup_verify)["tags"] if tag.startswith("active:harness-")
    ]
    assert len(final_tags) == 1


def test_activate_moves_tags_saves_previous_and_is_idempotent(setup_verify: dict) -> None:
    target_id = "sha256:" + "4" * 64
    state = docker_state(setup_verify)
    state["images"][target_id] = {"user": "compass", "labels": {}, "layers": ["layer:target"]}
    (setup_verify["state"] / "state.json").write_text(json.dumps(state), encoding="utf-8")

    result = run_cli(setup_verify, "activate", target_id, "--image", "active:test")
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    state = docker_state(setup_verify)
    assert state["tags"]["active:test"] == target_id
    assert state["tags"]["active:previous"] == "sha256:" + "2" * 64

    before_log = len(docker_log(setup_verify))
    again = run_cli(setup_verify, "activate", target_id, "--image", "active:test")
    assert again.returncode == 0, again.stderr
    assert not [e for e in docker_log(setup_verify)[before_log:] if e["cmd"] == "tag"]
    assert docker_state(setup_verify)["tags"]["active:previous"] == "sha256:" + "2" * 64


def test_activate_rejects_missing_image_and_preserves_latest_on_tag_failure(
    setup_verify: dict,
) -> None:
    missing = "sha256:" + "9" * 64
    before = docker_state(setup_verify)
    result = run_cli(setup_verify, "activate", missing, "--image", "active:test")
    assert result.returncode != 0
    assert docker_state(setup_verify)["tags"] == before["tags"]

    target_id = "sha256:" + "4" * 64
    state = docker_state(setup_verify)
    state["images"][target_id] = {"user": "compass", "labels": {}, "layers": ["layer:target"]}
    (setup_verify["state"] / "state.json").write_text(json.dumps(state), encoding="utf-8")
    set_control(setup_verify, {"fail_tags": ["active:test"]})
    failed = run_cli(setup_verify, "activate", target_id, "--image", "active:test")
    assert failed.returncode != 0
    assert docker_state(setup_verify)["tags"]["active:test"] == "sha256:" + "2" * 64

    set_control(setup_verify, {"fail_tags": ["active:previous"]})
    failed_previous = run_cli(setup_verify, "activate", target_id, "--image", "active:test")
    assert failed_previous.returncode != 0
    assert docker_state(setup_verify)["tags"]["active:test"] == "sha256:" + "2" * 64


def test_activate_allows_returning_to_image_without_harness_labels(setup_verify: dict) -> None:
    target_id = "sha256:" + "4" * 64
    state = docker_state(setup_verify)
    state["images"][target_id] = {"user": "compass", "labels": {}, "layers": ["layer:target"]}
    (setup_verify["state"] / "state.json").write_text(json.dumps(state), encoding="utf-8")
    assert run_cli(setup_verify, "activate", target_id, "--image", "active:test").returncode == 0
    old_id = "sha256:" + "2" * 64
    returned = run_cli(setup_verify, "activate", old_id, "--image", "active:test")
    assert returned.returncode == 0, returned.stderr
    state = docker_state(setup_verify)
    assert state["tags"]["active:test"] == old_id
    assert state["tags"]["active:previous"] == target_id


def test_status_reports_up_to_date_drift_and_unavailable_without_modifying(
    setup_verify: dict,
) -> None:
    before = json.dumps(docker_state(setup_verify), sort_keys=True)
    drift = run_cli(setup_verify, "status", "--base", "base:test", "--image", "active:test")
    assert drift.returncode == 3
    assert f"pinned: {setup_verify['old']}" in drift.stdout
    assert "status: drift" in drift.stdout
    assert json.dumps(docker_state(setup_verify), sort_keys=True) == before

    prepared = run_cli(setup_verify, *prepare_args(setup_verify))
    assert prepared.returncode == 0, prepared.stderr
    image_id = prepared.stdout.strip()
    activated = run_cli(setup_verify, "activate", image_id, "--image", "active:test")
    assert activated.returncode == 0, activated.stderr
    snapshot = json.dumps(docker_state(setup_verify), sort_keys=True)
    up_to_date = run_cli(setup_verify, "status", "--base", "base:test", "--image", "active:test")
    assert up_to_date.returncode == 0
    assert f"active: {setup_verify['old']}" in up_to_date.stdout
    assert "status: up-to-date" in up_to_date.stdout
    assert json.dumps(docker_state(setup_verify), sort_keys=True) == snapshot

    state = json.loads(snapshot)
    del state["tags"]["active:test"]
    (setup_verify["state"] / "state.json").write_text(json.dumps(state), encoding="utf-8")
    unavailable = run_cli(setup_verify, "status", "--base", "base:test", "--image", "active:test")
    assert unavailable.returncode == 1
    assert f"pinned: {setup_verify['old']}" in unavailable.stdout
    assert json.dumps(docker_state(setup_verify), sort_keys=True) == json.dumps(
        state, sort_keys=True
    )

    bad_host = run_cli(
        setup_verify,
        "status",
        "--base",
        "base:test",
        "--image",
        "active:test",
        env_extra={"DOCKER_HOST": "tcp://127.0.0.1:2375"},
    )
    assert bad_host.returncode == 1


def test_prepare_never_leaks_tokens_to_docker_labels_context_output_or_files(
    setup_verify: dict,
) -> None:
    sentinel = "SECRET-CENTINEL-97"
    set_control(setup_verify, {"sentinel": sentinel})
    result = run_cli(
        setup_verify,
        *prepare_args(setup_verify),
        env_extra={"GH_TOKEN": sentinel, "GITHUB_TOKEN": sentinel},
    )
    assert result.returncode == 0, result.stderr
    assert sentinel not in result.stdout
    assert sentinel not in result.stderr
    assert result.stdout.strip().startswith("sha256:")
    entries = docker_log(setup_verify)
    assert entries
    assert sentinel not in json.dumps(entries)
    assert all(not entry.get("context_sentinel") for entry in entries)
    assert sentinel not in (setup_verify["state"] / "state.json").read_text()
    assert (
        sentinel not in (setup_verify["root"] / "docker" / "Dockerfile.verify-harness").read_text()
    )
    assert not any(
        sentinel.encode() in p.read_bytes() for p in setup_verify["tmp"].rglob("*") if p.is_file()
    )
    git_entries = git_log(setup_verify)
    fetch_entries = [e for e in git_entries if "fetch" in e["args"]]
    assert len(fetch_entries) == 1
    assert fetch_entries[0]["env"].get("GH_TOKEN") == sentinel
    for entry in git_entries:
        if "fetch" not in entry["args"]:
            assert sentinel not in json.dumps(entry["env"])
        assert all(sentinel not in arg for arg in entry["args"])


def test_prepare_runs_prepared_check_script_not_clone_trap(setup_verify: dict) -> None:
    trap = setup_verify["repo"] / "scripts" / "check_factory_verify.sh"
    write_executable(trap, "#!/usr/bin/env bash\necho 'clone trap used' >&2\nexit 87\n")
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode == 0, result.stderr
    assert "clone trap used" not in result.stderr
    assert f"Factory {setup_verify['revision']}" in result.stderr


def test_prepare_rejects_symlinked_prepared_check_script(
    setup_verify: dict, tmp_path: Path
) -> None:
    script = setup_verify["root"] / "scripts" / "check_factory_verify.sh"
    external = tmp_path / "external-check.sh"
    write_executable(external, "#!/usr/bin/env bash\nexit 0\n")
    script.unlink()
    script.symlink_to(external)
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode != 0
    assert not docker_log(setup_verify)


@pytest.mark.parametrize(
    "control",
    [
        {"inspect_daemon_error": {"inspect:active:harness-": True}},
        {"inspect_invalid_json": {"inspect:active:harness-": True}},
    ],
)
def test_prepare_fails_without_build_when_final_inspect_is_not_missing(
    setup_verify: dict, control: dict
) -> None:
    before = docker_state(setup_verify)
    set_control(setup_verify, control)
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode != 0
    assert not [entry for entry in docker_log(setup_verify) if entry["cmd"] == "build"]
    assert docker_state(setup_verify) == before


def test_prepare_final_inspect_timeout_fails_without_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = build_verify_setup(tmp_path)
    before = docker_state(setup)
    set_control(setup, {"sleep": {"inspect:active:harness-": 2}})
    monkeypatch.setenv("PATH", setup["env"]["PATH"])
    monkeypatch.setenv("DOCKER_HOST", setup["env"]["DOCKER_HOST"])
    monkeypatch.setenv("TMPDIR", setup["env"]["TMPDIR"])
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    module = load_module(setup["root"] / "scripts" / "verify_image.py")
    monkeypatch.setattr(module, "SHORT_TIMEOUT", 0.2)
    with pytest.raises(RuntimeError, match="timed out"):
        module.prepare(
            setup["revision"],
            str(setup["repo"]),
            "base:test",
            "active:test",
            root=setup["root"],
        )
    assert not [entry for entry in docker_log(setup) if entry["cmd"] == "build"]
    assert docker_state(setup) == before


def test_prepare_builds_after_confirmed_missing_final_image(setup_verify: dict) -> None:
    result = run_cli(setup_verify, *prepare_args(setup_verify))
    assert result.returncode == 0, result.stderr
    assert len([entry for entry in docker_log(setup_verify) if entry["cmd"] == "build"]) == 1


def test_prepare_candidate_tags_are_unique_and_cleanup_only_own(setup_verify: dict) -> None:
    state = docker_state(setup_verify)
    foreign = "active:candidate-foreign"
    state["tags"][foreign] = state["tags"]["active:test"]
    (setup_verify["state"] / "state.json").write_text(json.dumps(state), encoding="utf-8")

    def build_tags() -> list[str]:
        return [
            entry["args"][entry["args"].index("--tag") + 1]
            for entry in docker_log(setup_verify)
            if entry["cmd"] == "build"
        ]

    set_control(setup_verify, {"fail_stages": ["factory"]})
    first = run_cli(setup_verify, *prepare_args(setup_verify))
    assert first.returncode != 0
    first_tags = build_tags()
    assert len(first_tags) == 1
    assert first_tags[0] != foreign
    assert [entry["ref"] for entry in docker_log(setup_verify) if entry["cmd"] == "rm"] == [
        first_tags[0]
    ]
    assert foreign in docker_state(setup_verify)["tags"]

    log_before = len(docker_log(setup_verify))
    setup_verify["control"].write_text(json.dumps({"fail_fetch": True}), encoding="utf-8")
    failed_download = run_cli(setup_verify, *prepare_args(setup_verify))
    assert failed_download.returncode != 0
    new_entries = docker_log(setup_verify)[log_before:]
    assert not [entry for entry in new_entries if entry["cmd"] in {"build", "rm"}]
    assert foreign in docker_state(setup_verify)["tags"]

    setup_verify["control"].write_text(json.dumps({}), encoding="utf-8")
    set_control(setup_verify, {})
    log_before = len(docker_log(setup_verify))
    second = run_cli(setup_verify, *prepare_args(setup_verify))
    assert second.returncode == 0, second.stderr
    all_tags = build_tags()
    assert len(all_tags) == 2
    assert all_tags[1] != all_tags[0]
    removals = [entry["ref"] for entry in docker_log(setup_verify) if entry["cmd"] == "rm"]
    assert removals == [all_tags[0], all_tags[1]]
    state = docker_state(setup_verify)
    assert foreign in state["tags"]
    assert not [
        tag for tag in state["tags"] if tag.startswith("active:candidate-") and tag != foreign
    ]
    assert any(tag.startswith("active:harness-") for tag in state["tags"])


@pytest.mark.parametrize(
    ("base", "image"),
    [
        ("active:test", "active:test"),
        ("base", "base:latest"),
        ("base:latest", "base"),
    ],
)
def test_prepare_and_status_reject_equal_base_and_image(
    setup_verify: dict, base: str, image: str
) -> None:
    before = docker_state(setup_verify)
    prepared = run_cli(setup_verify, *prepare_args(setup_verify, base=base, image=image))
    assert prepared.returncode != 0
    assert "base and image" in prepared.stderr
    status_result = run_cli(setup_verify, "status", "--base", base, "--image", image)
    assert status_result.returncode == 1
    assert "base and image" in status_result.stderr
    assert not docker_log(setup_verify)
    assert docker_state(setup_verify) == before


def test_prepare_cleanup_failure_warns_sanitized_and_keeps_original_error(
    setup_verify: dict,
) -> None:
    sentinel = "SECRET-CLEANUP-97"
    set_control(
        setup_verify,
        {
            "fail_stages": ["factory"],
            "fail": {"rm:active:candidate-": True},
            "echo_rm_secret": sentinel,
        },
    )
    result = run_cli(
        setup_verify,
        *prepare_args(setup_verify),
        env_extra={"GH_TOKEN": sentinel, "GITHUB_TOKEN": sentinel},
    )
    assert result.returncode != 0
    assert "Factory verification failed" in result.stderr
    assert "could not remove candidate tag" in result.stderr
    assert "[redacted]" in result.stderr
    assert sentinel not in result.stderr
    assert sentinel not in result.stdout


@pytest.mark.parametrize(
    "mutation",
    ["wrong_harness", "missing_harness", "wrong_inputs", "missing_inputs"],
)
def test_prepare_rejects_existing_final_image_with_mismatched_labels(
    setup_verify: dict, mutation: str
) -> None:
    first = run_cli(setup_verify, *prepare_args(setup_verify))
    assert first.returncode == 0, first.stderr
    state = docker_state(setup_verify)
    final_tags = [tag for tag in state["tags"] if tag.startswith("active:harness-")]
    assert len(final_tags) == 1
    final_tag = final_tags[0]
    image_id = state["tags"][final_tag]
    labels = state["images"][image_id]["labels"]
    if mutation == "wrong_harness":
        labels["compass.harness.sha"] = "0" * 40
    elif mutation == "missing_harness":
        del labels["compass.harness.sha"]
    elif mutation == "wrong_inputs":
        labels["compass.verify.inputs"] = "0" * 64
    else:
        del labels["compass.verify.inputs"]
    (setup_verify["state"] / "state.json").write_text(json.dumps(state), encoding="utf-8")
    before_docker = len(docker_log(setup_verify))
    before_git = len(git_log(setup_verify))

    result = run_cli(setup_verify, *prepare_args(setup_verify))

    assert result.returncode != 0
    assert "label" in result.stderr.lower()
    assert final_tag in result.stderr
    new_entries = docker_log(setup_verify)[before_docker:]
    assert {entry["cmd"] for entry in new_entries} == {"inspect"}
    assert len(git_log(setup_verify)) == before_git
    assert docker_state(setup_verify) == state


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("demo", "docker.io/library/demo:latest"),
        ("demo:previous", "docker.io/library/demo:previous"),
        ("org/app", "docker.io/org/app:latest"),
        ("org/app:tag", "docker.io/org/app:tag"),
        ("docker.io/library/demo:latest", "docker.io/library/demo:latest"),
        ("docker.io/org/app:tag", "docker.io/org/app:tag"),
        ("docker.io/demo", "docker.io/library/demo:latest"),
        ("docker.io/demo:previous", "docker.io/library/demo:previous"),
        ("index.docker.io/library/demo", "docker.io/library/demo:latest"),
        ("index.docker.io/demo", "docker.io/library/demo:latest"),
        ("index.docker.io/org/app:tag", "docker.io/org/app:tag"),
        ("localhost/demo", "localhost/demo:latest"),
        ("localhost:5000/demo", "localhost:5000/demo:latest"),
        ("localhost:5000/org/app:tag", "localhost:5000/org/app:tag"),
        ("registry.example:5000/org/app", "registry.example:5000/org/app:latest"),
    ],
)
def test_canonical_ref_normalizes_docker_references(raw: str, expected: str) -> None:
    module = load_module(PROJECT / "scripts" / "verify_image.py")
    assert module.canonical_ref(raw) == expected


@pytest.mark.parametrize(
    ("base", "image", "message"),
    [
        ("demo", "docker.io/library/demo:latest", "base and image"),
        ("org/app", "docker.io/org/app:latest", "base and image"),
        ("demo:previous", "demo:latest", "base and previous"),
        ("docker.io/library/demo:previous", "demo:latest", "base and previous"),
        ("docker.io/demo", "demo:latest", "base and image"),
        ("docker.io/demo:previous", "demo:latest", "base and previous"),
        ("index.docker.io/library/demo", "demo:latest", "base and image"),
        ("index.docker.io/demo", "demo:latest", "base and image"),
        (
            "compass-factory-verify-base:latest",
            "compass-factory-verify:previous",
            "image and previous",
        ),
    ],
)
def test_prepare_and_status_reject_canonical_reference_collisions(
    setup_verify: dict, base: str, image: str, message: str
) -> None:
    before = docker_state(setup_verify)
    prepared = run_cli(setup_verify, *prepare_args(setup_verify, base=base, image=image))
    assert prepared.returncode != 0
    assert message in prepared.stderr
    status_result = run_cli(setup_verify, "status", "--base", base, "--image", image)
    assert status_result.returncode == 1
    assert message in status_result.stderr
    assert not docker_log(setup_verify)
    assert docker_state(setup_verify) == before


@pytest.mark.parametrize(
    ("base", "image"),
    [
        ("compass-factory-verify-base:latest", "compass-factory-verify:latest"),
        ("docker.io/demo-base", "docker.io/demo:latest"),
        ("index.docker.io/library/demo-base", "demo:latest"),
    ],
)
def test_validate_image_pair_accepts_distinct_legitimate_references(
    base: str, image: str
) -> None:
    module = load_module(PROJECT / "scripts" / "verify_image.py")
    module.validate_image_pair(base, image)


def test_activate_rejects_image_reference_colliding_with_previous(
    setup_verify: dict,
) -> None:
    before = docker_state(setup_verify)
    result = run_cli(
        setup_verify,
        "activate",
        "sha256:" + "4" * 64,
        "--image",
        "demo:previous",
    )
    assert result.returncode != 0
    assert "image and previous" in result.stderr
    assert not docker_log(setup_verify)
    assert docker_state(setup_verify) == before
