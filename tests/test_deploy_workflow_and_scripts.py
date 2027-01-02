from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = PROJECT_ROOT / ".github" / "workflows" / "deploy.yml"
DEPLOY_VPS_SCRIPT = PROJECT_ROOT / "scripts" / "deploy_vps.sh"
VPS_REMOTE_SCRIPT = PROJECT_ROOT / "scripts" / "vps_remote_deploy.sh"


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.fixture(autouse=True)
def isolate_service_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never use the host's sudo. Individual tests may provide their own stub first."""
    guard = tmp_path / "test-tools"
    guard.mkdir()
    for name in ("sudo", "systemctl"):
        _write_executable(guard / name, "#!/bin/sh\nexit 1\n")
    monkeypatch.setenv("PATH", f"{guard}:{os.environ['PATH']}")


def test_workflow_checks_master_pushes_and_pull_requests() -> None:
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    assert data["name"] == "kband delivery"
    # PyYAML treats an unquoted "on" as True.
    assert (data.get("on") or data.get(True)) == {
        "push": {"branches": ["master"]},
        "pull_request": {"branches": ["master"]},
    }
    assert data["permissions"] == {"contents": "read"}
    assert not re.search(r"secrets\.|ssh|deploy_vps\.sh", raw, re.IGNORECASE)
    assert not WORKFLOW_PATH.with_name("ensayo21.yml").exists()

    (job,) = data["jobs"].values()
    assert "if" not in job
    assert not job.get("continue-on-error")
    steps = job["steps"]
    actions = {s["uses"].split("@")[0]: s.get("with", {}) for s in steps if "uses" in s}
    assert "actions/checkout" in actions
    assert actions["actions/setup-python"]["python-version"] == "3.12"
    assert actions["actions/setup-node"]["node-version"] == "22"

    checks = [
        line
        for step in steps
        if "if" not in step and not step.get("continue-on-error")
        for line in step.get("run", "").splitlines()
    ]
    assert {
        "python -m ruff check src tests",
        # Without a working jail the tests of the chat would be skipped, and nobody would know.
        "for tool in curl ss openssl git; do command -v $tool; done",
        "bwrap --unshare-all --ro-bind / / /usr/bin/true",
        "set -o pipefail",
        "python -m pytest -q -rsfE -n auto --dist loadfile"
        ' | tee "$RUNNER_TEMP/pytest.log" || {',
        "  exit 1",
        "npm --prefix web ci",
        "npm --prefix web run typecheck",
        "npm --prefix web run lint",
        "npm --prefix web run check:tokens",
        "npm --prefix web run test",
        "npm --prefix web run build",
        "test -f web/dist/index.html",
    } <= set(checks)


def test_deploy_vps_aborts_if_web_dist_index_missing_without_touching_vps(tmp_path: Path) -> None:
    source_dir = tmp_path / "repo"
    source_dir.mkdir()
    (source_dir / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls_log = tmp_path / "calls.log"
    _write_executable(bin_dir / "rsync", f"#!/usr/bin/env bash\necho rsync >> '{calls_log}'\n")
    _write_executable(bin_dir / "ssh", f"#!/usr/bin/env bash\necho ssh >> '{calls_log}'\n")

    key_file = tmp_path / "id_deploy"
    key_file.write_text("dummy-key\n", encoding="utf-8")
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("vps.example ssh-ed25519 AAAA\n", encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "SOURCE_DIR": str(source_dir),
            "DEPLOY_SHA": "abc1234",
            "VPS_HOST": "vps.example",
            "VPS_USER": "deploy",
            "DEPLOY_SSH_KEY_FILE": str(key_file),
            "DEPLOY_KNOWN_HOSTS_FILE": str(known_hosts),
        }
    )

    proc = subprocess.run(
        ["bash", str(DEPLOY_VPS_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "web/dist/index.html" in (proc.stdout + proc.stderr)
    assert not calls_log.exists(), "Must not invoke rsync or ssh when build output is missing"


def test_deploy_vps_syncs_with_exclusions_verified_ssh_and_runs_remote_script(
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "repo"
    (source_dir / "web" / "dist").mkdir(parents=True)
    (source_dir / "web" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    (source_dir / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rsync_args_file = tmp_path / "rsync_args.txt"
    ssh_args_file = tmp_path / "ssh_args.txt"
    ssh_stdin_file = tmp_path / "ssh_stdin.txt"

    _write_executable(
        bin_dir / "rsync",
        f"#!/usr/bin/env bash\nprintf '%s\\n' \"$@\" > '{rsync_args_file}'\n",
    )
    _write_executable(
        bin_dir / "ssh",
        (
            f"#!/usr/bin/env bash\n"
            f"printf '%s\\n' \"$@\" > '{ssh_args_file}'\n"
            f"cat > '{ssh_stdin_file}'\n"
        ),
    )

    key_file = tmp_path / "id_deploy"
    key_file.write_text("SECRET_PRIVATE_KEY_MATERIAL\n", encoding="utf-8")
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("vps.example ssh-ed25519 AAAA\n", encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "SOURCE_DIR": str(source_dir),
            "DEPLOY_SHA": "deadbeef1234",
            "VPS_HOST": "vps.example",
            "VPS_USER": "deploy",
            "VPS_PORT": "2222",
            "DEPLOY_SSH_KEY_FILE": str(key_file),
            "DEPLOY_KNOWN_HOSTS_FILE": str(known_hosts),
        }
    )

    proc = subprocess.run(
        ["bash", str(DEPLOY_VPS_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr

    rsync_args = rsync_args_file.read_text(encoding="utf-8")
    assert "--delete" in rsync_args
    assert "--delete-excluded" not in rsync_args
    for excluded in (
        ".git",
        "node_modules",
        ".venv",
        ".env",
        "factory.yaml",
        "factory.db*",
        ".worktrees",
        "artifacts",
    ):
        assert excluded in rsync_args
    assert "StrictHostKeyChecking=yes" in rsync_args
    assert f"UserKnownHostsFile={known_hosts}" in rsync_args
    assert "deploy@vps.example:/home/factory/src/compass-factory/" in rsync_args

    ssh_args = ssh_args_file.read_text(encoding="utf-8")
    assert "StrictHostKeyChecking=yes" in ssh_args
    assert f"UserKnownHostsFile={known_hosts}" in ssh_args
    assert "deploy@vps.example" in ssh_args
    assert "deadbeef1234" in ssh_args

    ssh_stdin = ssh_stdin_file.read_text(encoding="utf-8")
    assert "uv pip install" in ssh_stdin
    assert "compass-serve.service" in ssh_stdin

    output = proc.stdout + proc.stderr
    assert "deadbeef1234" in output
    assert "SECRET_PRIVATE_KEY_MATERIAL" not in output


def test_deploy_vps_publishes_bundle_deletes_stale_and_preserves_vps_local_data(
    tmp_path: Path,
) -> None:
    import shutil
    import sys

    source_dir = tmp_path / "repo"
    (source_dir / "web" / "dist" / "assets").mkdir(parents=True)
    (source_dir / "web" / "dist" / "index.html").write_text("<html>new</html>", encoding="utf-8")
    (source_dir / "web" / "dist" / "assets" / "app.js").write_text(
        "console.log(1);", encoding="utf-8"
    )
    (source_dir / "src" / "compass_factory").mkdir(parents=True)
    (source_dir / "src" / "compass_factory" / "app.py").write_text("APP = 1\n", encoding="utf-8")
    (source_dir / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    # Excluded artifacts in source
    (source_dir / ".git").mkdir()
    (source_dir / ".git" / "HEAD").write_text("ref: refs/heads/master\n", encoding="utf-8")
    (source_dir / "node_modules" / "pkg").mkdir(parents=True)
    (source_dir / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
    (source_dir / "web" / "node_modules" / "vite").mkdir(parents=True)
    (source_dir / "web" / "node_modules" / "vite" / "index.js").write_text("v", encoding="utf-8")
    (source_dir / ".venv" / "bin").mkdir(parents=True)
    (source_dir / ".venv" / "bin" / "python").write_text("local-venv", encoding="utf-8")
    (source_dir / ".env").write_text("LOCAL_SECRET=bad\n", encoding="utf-8")
    (source_dir / "factory.yaml").write_text("local: true\n", encoding="utf-8")
    (source_dir / "factory.db").write_text("local-db", encoding="utf-8")

    # Pre-existing VPS destination directory
    dest_dir = tmp_path / "vps_src"
    (dest_dir / "web" / "dist").mkdir(parents=True)
    (dest_dir / "web" / "dist" / "old_chunk.js").write_text("stale", encoding="utf-8")
    (dest_dir / "stale_old_file.py").write_text("stale", encoding="utf-8")
    (dest_dir / ".env").write_text("SECRET=vps-only\n", encoding="utf-8")
    (dest_dir / ".env.local").write_text("LOCAL=vps-only\n", encoding="utf-8")
    (dest_dir / "factory.yaml").write_text("vps: true\n", encoding="utf-8")
    (dest_dir / "factory.db").write_text("sqlite-data", encoding="utf-8")
    (dest_dir / "factory.db-wal").write_text("wal-data", encoding="utf-8")
    (dest_dir / ".venv" / "bin").mkdir(parents=True)
    (dest_dir / ".venv" / "bin" / "python").write_text("vps-venv", encoding="utf-8")
    (dest_dir / ".worktrees" / "task-1").mkdir(parents=True)
    (dest_dir / ".worktrees" / "task-1" / "work.py").write_text("wt", encoding="utf-8")
    (dest_dir / "artifacts" / "run-1").mkdir(parents=True)
    (dest_dir / "artifacts" / "run-1" / "log.txt").write_text("art", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real_rsync = shutil.which("rsync")
    if real_rsync:
        _write_executable(
            bin_dir / "rsync",
            f"""#!/usr/bin/env bash
args=()
skip_next=0
for arg in "$@"; do
  if [[ "$skip_next" -eq 1 ]]; then
    skip_next=0
    continue
  fi
  if [[ "$arg" == "-e" ]]; then
    skip_next=1
    continue
  fi
  if [[ "$arg" == *:* ]]; then
    args+=("{dest_dir}/")
  else
    args+=("$arg")
  fi
done
exec "{real_rsync}" "${{args[@]}}"
""",
        )
    else:
        _write_executable(
            bin_dir / "rsync",
            f"""#!{sys.executable}
import fnmatch
import shutil
import sys
from pathlib import Path

args = sys.argv[1:]
delete = "--delete" in args
delete_excluded = "--delete-excluded" in args
assert not delete_excluded, "Must never pass --delete-excluded"
excludes = [a.split("=", 1)[1] for a in args if a.startswith("--exclude=")]
positional = [a for a in args if not a.startswith("-")]
# positional[-2] is source/, positional[-1] is user@host:dest/ (after -e ssh_cmd)
src_root = Path(positional[-2])
dst_root = Path("{dest_dir}")

def is_excluded(rel: Path) -> bool:
    rel_str = rel.as_posix()
    parts = rel.parts
    for pat in excludes:
        clean = pat.rstrip("/")
        if fnmatch.fnmatch(rel_str, clean) or any(fnmatch.fnmatch(p, clean) for p in parts):
            return True
    return False

for item in sorted(src_root.rglob("*")):
    rel = item.relative_to(src_root)
    if is_excluded(rel):
        continue
    target = dst_root / rel
    if item.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)

if delete:
    for item in sorted(dst_root.rglob("*"), reverse=True):
        rel = item.relative_to(dst_root)
        if not delete_excluded and is_excluded(rel):
            continue
        if not (src_root / rel).exists():
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
""",
        )

    _write_executable(bin_dir / "ssh", "#!/usr/bin/env bash\ncat > /dev/null\n")

    key_file = tmp_path / "id_deploy"
    key_file.write_text("dummy-key\n", encoding="utf-8")
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("vps.example ssh-ed25519 AAAA\n", encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "SOURCE_DIR": str(source_dir),
            "DEPLOY_SHA": "cafebabe",
            "VPS_HOST": "vps.example",
            "VPS_USER": "deploy",
            "DEPLOY_SSH_KEY_FILE": str(key_file),
            "DEPLOY_KNOWN_HOSTS_FILE": str(known_hosts),
        }
    )

    proc = subprocess.run(
        ["bash", str(DEPLOY_VPS_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr

    # Published content
    assert (dest_dir / "web" / "dist" / "index.html").read_text(encoding="utf-8") == (
        "<html>new</html>"
    )
    assert (dest_dir / "web" / "dist" / "assets" / "app.js").is_file()
    assert (dest_dir / "src" / "compass_factory" / "app.py").read_text(encoding="utf-8") == (
        "APP = 1\n"
    )
    assert (dest_dir / "pyproject.toml").is_file()

    # Excluded source directories not copied
    assert not (dest_dir / ".git").exists()
    assert not (dest_dir / "node_modules").exists()
    assert not (dest_dir / "web" / "node_modules").exists()

    # Stale files deleted
    assert not (dest_dir / "stale_old_file.py").exists()
    assert not (dest_dir / "web" / "dist" / "old_chunk.js").exists()

    # VPS-local files preserved
    assert (dest_dir / ".env").read_text(encoding="utf-8") == "SECRET=vps-only\n"
    assert (dest_dir / ".env.local").read_text(encoding="utf-8") == "LOCAL=vps-only\n"
    assert (dest_dir / "factory.yaml").read_text(encoding="utf-8") == "vps: true\n"
    assert (dest_dir / "factory.db").read_text(encoding="utf-8") == "sqlite-data"
    assert (dest_dir / "factory.db-wal").read_text(encoding="utf-8") == "wal-data"
    assert (dest_dir / ".venv" / "bin" / "python").read_text(encoding="utf-8") == "vps-venv"
    assert (dest_dir / ".worktrees" / "task-1" / "work.py").read_text(encoding="utf-8") == "wt"
    assert (dest_dir / "artifacts" / "run-1" / "log.txt").read_text(encoding="utf-8") == "art"


def test_deploy_vps_stops_if_rsync_fails_without_calling_ssh(tmp_path: Path) -> None:
    source_dir = tmp_path / "repo"
    (source_dir / "web" / "dist").mkdir(parents=True)
    (source_dir / "web" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ssh_called = tmp_path / "ssh_called"
    _write_executable(bin_dir / "rsync", "#!/usr/bin/env bash\nexit 23\n")
    _write_executable(bin_dir / "ssh", f"#!/usr/bin/env bash\ntouch '{ssh_called}'\n")

    key_file = tmp_path / "id_deploy"
    key_file.write_text("dummy-key\n", encoding="utf-8")
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("vps.example ssh-ed25519 AAAA\n", encoding="utf-8")

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "SOURCE_DIR": str(source_dir),
            "DEPLOY_SHA": "abc1234",
            "VPS_HOST": "vps.example",
            "VPS_USER": "deploy",
            "DEPLOY_SSH_KEY_FILE": str(key_file),
            "DEPLOY_KNOWN_HOSTS_FILE": str(known_hosts),
        }
    )

    proc = subprocess.run(
        ["bash", str(DEPLOY_VPS_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert not ssh_called.exists(), "Must not invoke ssh remote deploy when rsync fails"


def _init_bare_and_clone(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=master", str(bare)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "ci@example.com"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "CI"], check=True)
    (seed / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "init"], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "origin", "master"], check=True)

    clone = tmp_path / "repos" / "compass-factory"
    subprocess.run(["git", "clone", str(bare), str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.email", "ci@example.com"], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.name", "CI"], check=True)
    return bare, clone


def _setup_fake_vps_bins(
    bin_dir: Path,
    *,
    uv_exit: int = 0,
    inactive_service: str = "",
    health_body: str = '{"status":"ok"}',
    health_code: str = "200",
) -> Path:
    log_file = bin_dir.parent / "vps_commands.log"
    _write_executable(
        bin_dir / "uv",
        f"""#!/usr/bin/env bash
echo "uv $*" >> '{log_file}'
[[ "$PWD" == "$DEPLOY_SRC_DIR" ]] || exit 91
exit {uv_exit}
""",
    )
    _write_executable(
        bin_dir / "systemctl",
        f"""#!/usr/bin/env bash
echo "systemctl $*" >> '{log_file}'
if [[ "$1" == "is-active" ]]; then
  svc="${{@: -1}}"
  if [[ "$svc" == "{inactive_service}" ]]; then
    exit 3
  fi
fi
exit 0
""",
    )
    _write_executable(
        bin_dir / "curl",
        f"""#!/usr/bin/env bash
echo "curl $*" >> '{log_file}'
printf '%s\\n%s' '{health_body}' '{health_code}'
""",
    )
    return log_file


def test_vps_remote_deploy_runs_uv_only_on_pyproject_change_and_retries_after_failure(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nname='compass-factory'\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    _, clone = _init_bare_and_clone(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    # 1. First run: uv fails -> deploy fails and does NOT record pyproject hash
    log_file = _setup_fake_vps_bins(bin_dir, uv_exit=1)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-1",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_SKIP_CHOWN": "1",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "2",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )
    fail_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert fail_proc.returncode != 0
    assert not (state_dir / "pyproject.toml.sha256").exists()
    assert "systemctl" not in log_file.read_text(encoding="utf-8")

    # 2. Second run with same pyproject.toml: uv must be retried because previous attempt failed
    log_file.unlink()
    _setup_fake_vps_bins(bin_dir, uv_exit=0)
    ok_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert ok_proc.returncode == 0, ok_proc.stderr
    assert (state_dir / "pyproject.toml.sha256").is_file()
    cmds = log_file.read_text(encoding="utf-8")
    assert f"uv pip install --python {tmp_path}/.venv/bin/python -e {src_dir}[web]" in cmds

    # 3. Third run with unchanged pyproject.toml: uv must be skipped
    log_file.unlink()
    skip_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert skip_proc.returncode == 0, skip_proc.stderr
    assert "uv pip install" not in log_file.read_text(encoding="utf-8")

    # 4. Modify pyproject.toml after a valid hash exists, but uv fails ->
    #    must keep old hash and NOT update it to the new file's hash
    hash_file = state_dir / "pyproject.toml.sha256"
    old_hash = hash_file.read_text(encoding="utf-8").strip()
    (src_dir / "pyproject.toml").write_text("[project]\nname='compass-factory'\nversion='0.2.0'\n")
    log_file.unlink()
    _setup_fake_vps_bins(bin_dir, uv_exit=1)
    change_fail_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert change_fail_proc.returncode != 0
    assert "uv pip install" in log_file.read_text(encoding="utf-8")
    assert hash_file.read_text(encoding="utf-8").strip() == old_hash

    # 5. Retry after failed update with uv succeeding -> updates hash to new value
    log_file.unlink()
    _setup_fake_vps_bins(bin_dir, uv_exit=0)
    change_ok_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert change_ok_proc.returncode == 0, change_ok_proc.stderr
    assert "uv pip install" in log_file.read_text(encoding="utf-8")
    new_hash = hash_file.read_text(encoding="utf-8").strip()
    assert new_hash != old_hash


def test_vps_remote_deploy_git_pull_ff_only_skips_dirty_or_non_master_and_fails_on_divergence(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    bare, clone = _init_bare_and_clone(tmp_path)

    # Push a new commit to bare via a second clone
    pusher = tmp_path / "pusher"
    subprocess.run(["git", "clone", str(bare), str(pusher)], check=True)
    subprocess.run(["git", "-C", str(pusher), "config", "user.email", "ci@example.com"], check=True)
    subprocess.run(["git", "-C", str(pusher), "config", "user.name", "CI"], check=True)
    (pusher / "new.txt").write_text("upstream\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(pusher), "add", "new.txt"], check=True)
    subprocess.run(["git", "-C", str(pusher), "commit", "-m", "upstream"], check=True)
    subprocess.run(["git", "-C", str(pusher), "push", "origin", "master"], check=True)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _setup_fake_vps_bins(bin_dir)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-git",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_SKIP_CHOWN": "1",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "2",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )

    # Untracked file -> dirty working tree -> skip pull, deploy still succeeds
    (clone / "untracked.txt").write_text("wip\n", encoding="utf-8")
    dirty_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert dirty_proc.returncode == 0, dirty_proc.stderr
    assert not (clone / "new.txt").exists()
    (clone / "untracked.txt").unlink()

    # Non-master branch -> skip pull, deploy still succeeds
    subprocess.run(["git", "-C", str(clone), "checkout", "-b", "feature/wip"], check=True)
    branch_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert branch_proc.returncode == 0, branch_proc.stderr
    assert not (clone / "new.txt").exists()

    # Clean master -> fast-forward pull succeeds
    subprocess.run(["git", "-C", str(clone), "checkout", "master"], check=True)
    ff_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert ff_proc.returncode == 0, ff_proc.stderr
    assert (clone / "new.txt").is_file()

    # Diverged local commit on master -> pull --ff-only fails -> deploy fails
    (clone / "local.txt").write_text("local\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(clone), "add", "local.txt"], check=True)
    subprocess.run(["git", "-C", str(clone), "commit", "-m", "local"], check=True)
    (pusher / "upstream2.txt").write_text("u2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(pusher), "add", "upstream2.txt"], check=True)
    subprocess.run(["git", "-C", str(pusher), "commit", "-m", "u2"], check=True)
    subprocess.run(["git", "-C", str(pusher), "push", "origin", "master"], check=True)

    div_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert div_proc.returncode != 0


def test_vps_remote_deploy_fails_if_git_status_errors_without_pulling(tmp_path: Path) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    _, clone = _init_bare_and_clone(tmp_path)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _setup_fake_vps_bins(bin_dir)
    git_calls = tmp_path / "git_calls.log"
    real_git = "/usr/bin/git"
    _write_executable(
        bin_dir / "git",
        f"""#!/usr/bin/env bash
echo "git $*" >> '{git_calls}'
if [[ "$*" == *" status --porcelain"* ]]; then
  exit 128
fi
exec '{real_git}' "$@"
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-git-err",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_SKIP_CHOWN": "1",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "1",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )
    proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert proc.returncode != 0
    logged = git_calls.read_text(encoding="utf-8")
    assert "pull" not in logged, "Must not run git pull when git status fails"


def test_vps_remote_deploy_fails_when_service_inactive_or_health_times_out(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    _, clone = _init_bare_and_clone(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-health",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_SKIP_CHOWN": "1",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "1",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )

    # Inactive service -> fail
    _setup_fake_vps_bins(bin_dir, inactive_service="compass-worker.service")
    svc_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert svc_proc.returncode != 0

    # Health endpoint returns 503 -> timeout -> fail
    _setup_fake_vps_bins(bin_dir, health_body='{"status":"starting"}', health_code="503")
    health_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert health_proc.returncode != 0


def test_vps_remote_deploy_health_check_aborts_on_hung_server_within_timeout(
    tmp_path: Path,
) -> None:
    import socketserver
    import threading
    import time

    release_event = threading.Event()

    class _HangingHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            # Accept TCP connection and hang without sending HTTP response
            release_event.wait(timeout=10)

    class _ReusableTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        allow_reuse_address = True
        daemon_threads = True

    server = _ReusableTCPServer(("127.0.0.1", 0), _HangingHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        src_dir = tmp_path / "src" / "compass-factory"
        src_dir.mkdir(parents=True)
        (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
        state_dir = tmp_path / "state"
        _, clone = _init_bare_and_clone(tmp_path)

        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        _write_executable(bin_dir / "uv", "#!/usr/bin/env bash\nexit 0\n")
        _write_executable(bin_dir / "systemctl", "#!/usr/bin/env bash\nexit 0\n")

        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{bin_dir}:{env['PATH']}",
                "DEPLOY_SHA": "sha-hung",
                "DEPLOY_SRC_DIR": str(src_dir),
                "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
                "DEPLOY_REPO_DIR": str(clone),
                "DEPLOY_STATE_DIR": str(state_dir),
                "DEPLOY_SKIP_CHOWN": "1",
                "DEPLOY_HEALTH_URL": f"http://127.0.0.1:{port}/api/health",
                "DEPLOY_HEALTH_TIMEOUT_SEC": "1",
                "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
            }
        )
        start = time.monotonic()
        proc = subprocess.run(
            ["bash", str(VPS_REMOTE_SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            timeout=4,
        )
        elapsed = time.monotonic() - start
        assert proc.returncode != 0
        assert elapsed < 3.5
        assert "stage=health_check result=failed" in proc.stderr
    finally:
        release_event.set()
        server.shutdown()
        server.server_close()


def test_vps_remote_deploy_real_http_health_endpoint_and_ownership(tmp_path: Path) -> None:
    import http.server
    import threading

    class _HealthHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _HealthHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        src_dir = tmp_path / "src" / "compass-factory"
        src_dir.mkdir(parents=True)
        (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
        state_dir = tmp_path / "state"
        _, clone = _init_bare_and_clone(tmp_path)

        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        chown_log = tmp_path / "chown.log"
        import pwd

        current_user = pwd.getpwuid(os.geteuid()).pw_name
        _write_executable(bin_dir / "uv", "#!/usr/bin/env bash\nexit 0\n")
        _write_executable(bin_dir / "systemctl", "#!/usr/bin/env bash\nexit 0\n")
        _write_executable(
            bin_dir / "chown",
            f"#!/usr/bin/env bash\necho \"chown $*\" >> '{chown_log}'\n",
        )

        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{bin_dir}:{env['PATH']}",
                "DEPLOY_SHA": "sha-real-http",
                "DEPLOY_SRC_DIR": str(src_dir),
                "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
                "DEPLOY_REPO_DIR": str(clone),
                "DEPLOY_STATE_DIR": str(state_dir),
                "DEPLOY_OWNER": current_user,
                "DEPLOY_SKIP_CHOWN": "0",
                "DEPLOY_HEALTH_URL": f"http://127.0.0.1:{port}/api/health",
                "DEPLOY_HEALTH_TIMEOUT_SEC": "5",
                "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
            }
        )
        proc = subprocess.run(
            ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
        )
        assert proc.returncode == 0, proc.stderr
        assert "stage=health_check result=ok" in proc.stdout
        if os.geteuid() == 0:
            assert (
                f"chown -R {current_user}:{current_user} {src_dir}"
                in chown_log.read_text(encoding="utf-8")
            )
    finally:
        server.shutdown()
        server.server_close()


def test_vps_remote_deploy_enforces_and_verifies_ownership_for_non_root_ssh_users(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    _, clone = _init_bare_and_clone(tmp_path)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cmd_log = _setup_fake_vps_bins(bin_dir)

    def _write_identity_shims(*, uid: str, user: str, sudo_ok: bool, wrong_owner: str) -> None:
        _write_executable(
            bin_dir / "id",
            f"""#!/usr/bin/env bash
if [[ "${{1:-}}" == "-u" ]]; then
  echo "{uid}"
elif [[ "${{1:-}}" == "-un" ]]; then
  echo "{user}"
else
  /usr/bin/id "$@"
fi
""",
        )
        _write_executable(
            bin_dir / "sudo",
            f"""#!/usr/bin/env bash
echo "sudo $*" >> '{cmd_log}'
if [[ "${{1:-}}" == "-n" ]] && [[ "${{2:-}}" == "true" ]]; then
  exit {0 if sudo_ok else 1}
fi
if [[ "${{1:-}}" == "-n" ]] && [[ "${{2:-}}" == "chown" ]]; then
  exit {0 if sudo_ok else 1}
fi
exit {0 if sudo_ok else 1}
""",
        )
        _write_executable(
            bin_dir / "find",
            f"""#!/usr/bin/env bash
if [[ -n "{wrong_owner}" ]]; then
  echo "{wrong_owner}"
fi
exit 0
""",
        )

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-owner",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_OWNER": "factory",
            "DEPLOY_SKIP_CHOWN": "0",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "1",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )

    # 1. Non-root user 'deploy' without passwordless sudo -> must fail before uv/systemctl
    _write_identity_shims(uid="1000", user="deploy", sudo_ok=False, wrong_owner=str(src_dir))
    no_sudo_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert no_sudo_proc.returncode != 0
    assert "stage=ownership result=failed" in no_sudo_proc.stderr
    assert "uv " not in (cmd_log.read_text(encoding="utf-8") if cmd_log.exists() else "")

    # 2. Non-root user 'deploy' with passwordless sudo -> runs sudo -n chown and succeeds
    if cmd_log.exists():
        cmd_log.unlink()
    _write_identity_shims(uid="1000", user="deploy", sudo_ok=True, wrong_owner="")
    sudo_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert sudo_proc.returncode == 0, sudo_proc.stderr
    assert f"sudo -n chown -R factory:factory {src_dir}" in cmd_log.read_text(encoding="utf-8")

    # 3. User is 'factory' but a stray file has wrong owner -> verification fails
    _write_identity_shims(
        uid="1000", user="factory", sudo_ok=False, wrong_owner=str(src_dir / "stray.py")
    )
    stray_proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert stray_proc.returncode != 0
    assert "stage=ownership result=failed" in stray_proc.stderr


def test_vps_remote_deploy_skips_git_pull_on_untracked_files_even_if_show_untracked_no(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    bare, clone = _init_bare_and_clone(tmp_path)

    # Push a new commit to bare via a second clone
    pusher = tmp_path / "pusher"
    subprocess.run(["git", "clone", str(bare), str(pusher)], check=True)
    subprocess.run(["git", "-C", str(pusher), "config", "user.email", "ci@example.com"], check=True)
    subprocess.run(["git", "-C", str(pusher), "config", "user.name", "CI"], check=True)
    (pusher / "new.txt").write_text("upstream\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(pusher), "add", "new.txt"], check=True)
    subprocess.run(["git", "-C", str(pusher), "commit", "-m", "upstream"], check=True)
    subprocess.run(["git", "-C", str(pusher), "push", "origin", "master"], check=True)

    # Configure clone to hide untracked files by default
    subprocess.run(
        ["git", "-C", str(clone), "config", "status.showUntrackedFiles", "no"],
        check=True,
    )
    (clone / "untracked.txt").write_text("wip\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _setup_fake_vps_bins(bin_dir)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-untracked",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_SKIP_CHOWN": "1",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "1",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )

    proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr
    assert "stage=git_pull result=skipped reason=dirty_working_tree" in proc.stdout
    assert not (clone / "new.txt").exists(), "Must not pull when untracked files exist"


def test_vps_remote_deploy_fails_health_check_when_curl_exits_nonzero_despite_200_ok(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    _, clone = _init_bare_and_clone(tmp_path)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _setup_fake_vps_bins(bin_dir)
    # Override curl to emit HTTP 200 + valid JSON but exit 28 (timeout)
    _write_executable(
        bin_dir / "curl",
        """#!/usr/bin/env bash
printf '{"status":"ok"}\\n200'
exit 28
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-curl-28",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_SKIP_CHOWN": "1",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "1",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )

    proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert proc.returncode != 0
    assert "stage=health_check result=failed" in proc.stderr


def test_vps_remote_deploy_uses_sudo_for_systemctl_when_sudo_limited_to_systemctl(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src" / "compass-factory"
    src_dir.mkdir(parents=True)
    (src_dir / "pyproject.toml").write_text("[project]\nversion='0.1.0'\n")
    state_dir = tmp_path / "state"
    _, clone = _init_bare_and_clone(tmp_path)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cmd_log = _setup_fake_vps_bins(bin_dir)
    _write_executable(
        bin_dir / "id",
        """#!/usr/bin/env bash
if [[ "${1:-}" == "-u" ]]; then
  echo "1000"
elif [[ "${1:-}" == "-un" ]]; then
  echo "deploy"
else
  /usr/bin/id "$@"
fi
""",
    )
    # Unprivileged systemctl fails; sudo -n true and sudo -n systemctl --version fail;
    # only sudo -n systemctl restart/is-active are permitted by sudoers.
    _write_executable(
        bin_dir / "systemctl",
        f"""#!/usr/bin/env bash
echo "unprivileged-systemctl $*" >> '{cmd_log}'
exit 1
""",
    )
    _write_executable(
        bin_dir / "sudo",
        f"""#!/usr/bin/env bash
echo "sudo $*" >> '{cmd_log}'
if [[ "${{1:-}}" == "-n" ]] && [[ "${{2:-}}" == "systemctl" ]]; then
  if [[ "${{3:-}}" == "restart" ]] || [[ "${{3:-}}" == "is-active" ]]; then
    exit 0
  fi
fi
exit 1
""",
    )

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "DEPLOY_SHA": "sha-sudo-limited",
            "DEPLOY_SRC_DIR": str(src_dir),
            "DEPLOY_VENV_PYTHON": str(tmp_path / ".venv" / "bin" / "python"),
            "DEPLOY_REPO_DIR": str(clone),
            "DEPLOY_STATE_DIR": str(state_dir),
            "DEPLOY_SKIP_CHOWN": "1",
            "DEPLOY_HEALTH_TIMEOUT_SEC": "1",
            "DEPLOY_HEALTH_INTERVAL_SEC": "0.1",
        }
    )

    proc = subprocess.run(
        ["bash", str(VPS_REMOTE_SCRIPT)], env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr
    assert "stage=systemd_restart result=ok" in proc.stdout
    logged = cmd_log.read_text(encoding="utf-8")
    assert "sudo -n systemctl restart" in logged
    assert "sudo -n systemctl is-active" in logged


def test_staging_refuses_default_directories_before_transfer(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "DEPLOY_SYSTEMD_SCOPE": "user",
        "DEPLOY_SERVICES": "staging-web.service",
        "DEPLOY_STATE_DIR": str(tmp_path),
        "VPS_USER": "deployer",
        "VPS_HOST": "vps.example",
        "DEPLOY_SSH_KEY_FILE": "unused",
        "DEPLOY_KNOWN_HOSTS_FILE": "unused",
    }
    result = subprocess.run(
        ["bash", str(DEPLOY_VPS_SCRIPT)], env=env, text=True, capture_output=True
    )
    assert result.returncode != 0
    assert "Dedicated runtime" in result.stderr
    assert "stage=sync" not in result.stdout


def test_workflow_publishes_only_the_checked_master_push_bundle() -> None:
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    (job,) = data["jobs"].values()
    steps = job["steps"]
    (upload,) = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
    assert steps[-1] == upload
    package = steps[-2]
    assert package["if"] == upload["if"] == (
        "github.event_name == 'push' && github.ref == 'refs/heads/master'"
    )
    assert not any(step.get("continue-on-error") for step in steps)
    assert package["run"].splitlines() == [
        r"""printf '%s\n' "$GITHUB_SHA" > web/dist/revision.txt""",
        'tar -C web/dist -czf "$RUNNER_TEMP/web.tgz" .',
        'cd "$RUNNER_TEMP"',
        "sha256sum web.tgz > web.sha256",
    ]
    artifact = upload["with"]
    assert artifact["name"] == "kband-ui-${{ github.sha }}"
    assert artifact["path"].splitlines() == [
        "${{ runner.temp }}/web.tgz",
        "${{ runner.temp }}/web.sha256",
    ]
    assert artifact["if-no-files-found"] == "error"


def test_deploy_readme_manual_image_procedure_waits_checks_queue_and_active_ids() -> None:
    text = (PROJECT_ROOT / "deploy" / "README.md").read_text(encoding="utf-8")
    section = text.split("### Primera activación en el servidor", 1)[1].split(
        "### Actualizar Harness", 1
    )[0]
    for status in ("RUNNING", "QUEUED", "AWAITING_APPROVAL", "PAUSED_COOLDOWN"):
        assert f"'{status}'" in section

    assert "while systemctl is-active --quiet kband-delivery.service" not in section
    assert "systemctl show -p ActiveState --value kband-delivery.service" in section
    for state in ("active", "activating", "deactivating", "inactive", "failed"):
        assert state in section
    assert "SECONDS" in section

    preflight_start = section.index(
        "```bash\nset -euo pipefail\nsudo systemctl stop kband-delivery.timer"
    )
    preflight = section[preflight_start : section.index("```", preflight_start + 8)]
    assert "state=$(systemctl show -p ActiveState --value kband-delivery.service)" in preflight
    assert re.search(r"inactive\|failed\)\s*\n\s*break", preflight)
    assert re.search(
        r"\*\)\s*\n\s*echo \"Estado inesperado: \$state\" >&2\s*\n\s*exit 1",
        preflight,
    )
    assert (
        "pending_status=0\n"
        "sudo test -e /var/lib/kband-delivery/pending || pending_status=$?\n"
        'case "$pending_status" in\n'
        "  0)\n"
        '    echo "Hay una entrega pendiente" >&2\n'
        "    exit 1\n"
        "    ;;\n"
        "  1)\n"
        "    ;;\n"
        "  *)\n"
        '    echo "No se pudo comprobar pending (rc=$pending_status)" >&2\n'
        "    exit 1\n"
        "    ;;\n"
        "esac"
    ) in preflight
    assert "if sudo test -e /var/lib/kband-delivery/pending" not in preflight
    assert "sudo test ! -e /var/lib/kband-delivery/pending" not in preflight

    task_query = section.index("SELECT status, count(*) FROM tasks")
    stop_worker = section.index("systemctl stop compass-worker")
    abort = section.index("exit 1", task_query)
    assert task_query < abort < stop_worker
    assert "if [ -n \"$active_tasks\" ]" in section

    step4 = section.split("4. Anotar", 1)[1].split("5. Desde", 1)[0]
    step5 = section.split("5. Desde", 1)[1].split("6. Ensayar", 1)[0]
    step6 = section.split("6. Ensayar", 1)[1].split("7. Guardar", 1)[0]
    assert step4.count('export PATH="$HOME/.local/bin:$PATH"') >= 1
    assert step5.count('export PATH="$HOME/.local/bin:$PATH"') >= 3
    assert step6.count('export PATH="$HOME/.local/bin:$PATH"') >= 2
    assert "set -euo pipefail" in section
    assert section.count('test "$(active_id)" = ') == 3
    assert "docker image inspect compass-factory-verify:latest --format '{{.Id}}'" in section
    assert ".next-*" in text
