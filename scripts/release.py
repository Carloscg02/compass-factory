"""Non-privileged part of kband delivery. Install alongside promote.py on the VPS."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

HOME = Path.home()
BASE = HOME / "kband"
RELEASES = BASE / "releases"
CURRENT = BASE / "current"
PROJECT = "Carloscg02/compass-factory"
REPO = HOME / "repos/compass-factory"
DB = HOME / "data/factory.db"
UV = HOME / ".local/bin/uv"
SHA = re.compile("[0-9a-f]{40}")
IMAGE_ID = re.compile("sha256:[0-9a-f]{64}")
DOCKER_HOST_RE = re.compile(r"unix://\S+")
DOCKER_REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*")
IMAGE_CONFIG_KEYS = frozenset({"docker_host", "base", "image"})
IMAGE_ATTEMPT_DELAY = 1800
IMAGE_PREPARE_TIMEOUT = 750


def run(*args, cwd=REPO, github=False, timeout=180, docker_host=None):
    # Only the GitHub CLI needs the service's GitHub configuration.
    env = {
        "HOME": str(HOME),
        "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "GIT_TERMINAL_PROMPT": "0",
        "LANG": "C.UTF-8",
    }
    if github:
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            if key in os.environ:
                env[key] = os.environ[key]
    if docker_host is not None:
        env["DOCKER_HOST"] = docker_host
    return subprocess.check_output(args, cwd=cwd, env=env, text=True, timeout=timeout).strip()


def _regular_file_kind(path):
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return "absent"
    return "regular" if stat.S_ISREG(mode) else "invalid"


def _image_config_kind():
    path = BASE / "verify-image.json"
    try:
        return _regular_file_kind(path)
    except OSError as exc:
        raise ValueError(f"Invalid {path}: {exc}") from exc


def _canonical_ref(value):
    name, separator, digest = value.partition("@")
    first, has_slash, rest = name.partition("/")
    if not has_slash or (first != "localhost" and "." not in first and ":" not in first):
        name = f"docker.io/library/{name}" if not has_slash else f"docker.io/{name}"
    else:
        if first == "index.docker.io":
            first = "docker.io"
        if first == "docker.io" and "/" not in rest:
            rest = f"library/{rest}"
        name = f"{first}/{rest}"
    if separator:
        return f"{name}@{digest}"
    slash = name.rfind("/")
    colon = name.rfind(":")
    return name if colon > slash else f"{name}:latest"


def _previous_ref(image):
    return f"{_docker_repository(image)}:previous"


def image_config():
    path = BASE / "verify-image.json"
    kind = _image_config_kind()
    if kind == "absent":
        return None
    if kind != "regular":
        raise ValueError(f"Invalid {path}: must be a regular file, not a symlink or directory")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Invalid {path}: {exc}") from exc
    if not isinstance(data, dict) or set(data) != IMAGE_CONFIG_KEYS:
        raise ValueError(f"Invalid {path}: expected exactly docker_host, base and image")
    for key in IMAGE_CONFIG_KEYS:
        if not isinstance(data[key], str) or not data[key]:
            raise ValueError(f"Invalid {path}: {key} must be a non-empty string")
    if not DOCKER_HOST_RE.fullmatch(data["docker_host"]):
        raise ValueError(f"Invalid {path}: docker_host must be a unix:// socket")
    for key in ("base", "image"):
        if not DOCKER_REF_RE.fullmatch(data[key]):
            raise ValueError(f"Invalid {path}: invalid {key} reference")
    canonical_base = _canonical_ref(data["base"])
    canonical_image = _canonical_ref(data["image"])
    canonical_previous = _canonical_ref(_previous_ref(data["image"]))
    if canonical_base == canonical_image:
        raise ValueError(f"Invalid {path}: base and image must be different references")
    if canonical_base == canonical_previous:
        raise ValueError(f"Invalid {path}: base and previous must be different references")
    if canonical_image == canonical_previous:
        raise ValueError(f"Invalid {path}: image and previous must be different references")
    return data


def _version_image_files(release):
    fixture = release / "docker" / "compass-harness.json"
    script = release / "scripts" / "verify_image.py"
    kinds = []
    for path in (fixture, script):
        try:
            kinds.append(_regular_file_kind(path))
        except OSError as exc:
            raise ValueError(f"Invalid verify image file {path}: {exc}") from exc
    if all(kind == "absent" for kind in kinds):
        return False
    if all(kind == "regular" for kind in kinds):
        return True
    raise ValueError(f"Incomplete or invalid verify image files in release {release.name}")


def _write_json_atomic(path, payload):
    temporary = path.with_name(f".{path.name}.{time.time_ns()}.tmp")
    try:
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _image_record(release):
    path = release / ".verify-image.json"
    try:
        kind = _regular_file_kind(path)
    except OSError as exc:
        raise ValueError(f"Invalid image record {path}: {exc}") from exc
    if kind == "absent":
        return None
    if kind != "regular":
        raise ValueError(f"Invalid image record {path}: must be a regular file")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Invalid image record {path}: {exc}") from exc
    if (
        not isinstance(data, dict)
        or set(data) != {"image", "served"}
        or not isinstance(data["image"], str)
        or not IMAGE_ID.fullmatch(data["image"])
        or not isinstance(data["served"], bool)
    ):
        raise ValueError(f"Invalid image record {path}")
    return data


def _docker_repository(image):
    slash = image.rfind("/")
    colon = image.rfind(":")
    return image[:colon] if colon > slash else image


def _docker(cfg, *args, timeout=15):
    return run("docker", *args, docker_host=cfg["docker_host"], timeout=timeout)


def _docker_inspect(cfg, ref):
    output = _docker(cfg, "image", "inspect", ref)
    try:
        data = json.loads(output)
        image_id = data[0]["Id"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Invalid docker inspect output for {ref}") from exc
    if not isinstance(image_id, str) or not image_id:
        raise RuntimeError(f"Invalid docker inspect output for {ref}")
    return image_id


def _move_latest(cfg, target_id):
    active_id = _docker_inspect(cfg, cfg["image"])
    target_id = _docker_inspect(cfg, target_id)
    if target_id == active_id:
        return
    previous = _previous_ref(cfg["image"])
    _docker(cfg, "tag", active_id, previous)
    _docker(cfg, "tag", target_id, cfg["image"])


def busy():
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as db:
        return bool(db.execute("SELECT 1 FROM tasks WHERE status='RUNNING' LIMIT 1").fetchone())


def backup(sha):
    path = BASE / "snapshots"
    path.mkdir(exist_ok=True)
    file = path / f"{sha}-{time.time_ns()}.db"
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as db, sqlite3.connect(file) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("SQLite backup failed")


def head():
    sha = run("git", "ls-remote", "--exit-code", "origin", "refs/heads/master").split()[0]
    if not SHA.fullmatch(sha):
        raise ValueError("Invalid origin/master")
    return sha


def approved(runs, sha):
    for item in runs:
        if (
            item["head_sha"] == sha
            and item["event"] == "push"
            and item["head_branch"] == "master"
            and item["head_repository"]["full_name"] == PROJECT
        ):
            if item["status"] == "completed" and item["conclusion"] == "success":
                return str(int(item["id"]))
            break
    return None


def unpack(package, dest, sha):
    bundle = package / "web.tgz"
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if (package / "web.sha256").read_text().split() != [digest, "web.tgz"]:
        raise ValueError("Bundle digest mismatch")
    with tarfile.open(bundle, "r:gz") as archive:
        if not all(m.isfile() or m.isdir() for m in archive):
            raise ValueError("Unexpected entry in UI package")
        archive.extractall(dest, filter="data")
    if (dest / "revision.txt").read_text().strip() != sha or not (dest / "index.html").is_file():
        raise ValueError("Wrong or incomplete UI package")
    if not list((dest / "assets").glob("index-*.js")):
        raise ValueError("Missing application entry point")


def prepare(sha, run_id):
    dest = RELEASES / sha
    if (dest / ".ready").is_file():
        return
    if dest.exists():
        # An interrupted build can only be retried in an unpublished directory.
        if dest.resolve() == CURRENT.resolve() or dest.is_symlink():
            raise ValueError("Refusing to overwrite an active release")
        dest.rename(BASE / f"incomplete-{sha}-{time.time_ns()}")
    run("git", "fetch", "--quiet", "origin", "master")
    if run("git", "rev-parse", "FETCH_HEAD") != sha:
        raise RuntimeError("Master advanced while preparing deployment")
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        package = Path(tmp)
        run(
            "gh",
            "run",
            "download",
            run_id,
            "-R",
            PROJECT,
            "-n",
            f"kband-ui-{sha}",
            "-D",
            tmp,
            github=True,
        )
        dest.mkdir()
        run("git", "archive", "-o", str(package / "src.tar"), sha)
        # GNU tar preserves the tracked relative symlinks used by Compass Harness.
        run("tar", "-xf", package / "src.tar", "-C", dest)
        unpack(package, dest / "web/dist", sha)
    record_assets(dest)
    venv = dest / ".venv"
    run(UV, "venv", "--python", sys.executable, venv, cwd=dest)
    run(UV, "pip", "install", "--python", venv / "bin/python", "-e", f"{dest}[web]", cwd=dest)
    run(venv / "bin/factory", "--help", cwd=dest)
    run(
        venv / "bin/factory",
        "config",
        "--repo",
        HOME / "repos/sandbox",
        "--global-config",
        HOME / "factory.yaml",
        cwd=dest,
    )
    (dest / ".ready").write_text(run_id)


def sync(sha):
    if run("git", "branch", "--show-current") != "master" or run(
        "git", "status", "--porcelain", "--untracked-files=normal"
    ):
        print("Working clone left untouched (local changes or other branch)")
        return
    run("git", "merge", "--quiet", "--ff-only", sha)
    if run("git", "rev-parse", "HEAD") != sha:
        raise RuntimeError("Local master is not at the approved revision")
    backlog_md = REPO / "docs/brain/backlog.md"
    factory_bin = CURRENT / ".venv/bin/factory"
    global_cfg = HOME / "factory.yaml"
    if backlog_md.is_file() and DB.is_file() and factory_bin.is_file():
        cmd = [str(factory_bin), "backlog", "import", "--repo", str(REPO), "--db", str(DB)]
        if global_cfg.is_file():
            cmd.extend(["--global-config", str(global_cfg)])
        try:
            print(run(*cmd, cwd=REPO))
        except Exception as exc:
            print(f"Backlog refresh skipped: {exc}")


def prepare_image(sha):
    if _image_config_kind() == "absent":
        return True
    config = image_config()
    dest = RELEASES / sha
    if not _version_image_files(dest):
        return True
    marker = dest / ".image-attempt"
    now = time.time()
    if marker.is_file():
        try:
            stamp = float(marker.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            stamp = marker.stat().st_mtime
        if now - stamp < IMAGE_ATTEMPT_DELAY:
            print("Verify image preparation deferred for 30 minutes", file=sys.stderr)
            return False
    marker.write_text(f"{now}\n", encoding="utf-8")
    image_id = run(
        sys.executable,
        "-I",
        str(dest / "scripts" / "verify_image.py"),
        "prepare",
        "--revision",
        sha,
        "--repo",
        str(REPO),
        "--base",
        config["base"],
        "--image",
        config["image"],
        github=True,
        timeout=IMAGE_PREPARE_TIMEOUT,
        docker_host=config["docker_host"],
    ).strip()
    if not IMAGE_ID.fullmatch(image_id):
        raise RuntimeError("Invalid verification image ID")
    _write_json_atomic(dest / ".verify-image.json", {"image": image_id, "served": False})
    marker.unlink(missing_ok=True)
    return True


def _switch_current(target):
    for stale in BASE.glob(".next-*"):
        if stale.is_symlink():
            stale.unlink(missing_ok=True)
    link = BASE / f".next-{time.time_ns()}"
    link.symlink_to(target)
    try:
        link.replace(CURRENT)
    finally:
        link.unlink(missing_ok=True)


def switch(sha):
    target = RELEASES / sha
    if not (target / ".ready").is_file():
        raise ValueError("Unprepared release")
    if _image_config_kind() == "absent":
        _switch_current(target)
        return
    complete = _version_image_files(target)
    record = _image_record(target)
    if complete and record is None:
        raise ValueError(f"Release {sha} lacks verify image record")
    served = bool(record and record["served"])
    try:
        config = image_config()
        if config is None:
            raise ValueError("Missing verify image configuration")
        current_release = CURRENT.resolve(strict=True)
        if current_release != target.resolve():
            active_id = _docker_inspect(config, config["image"])
            _write_json_atomic(
                current_release / ".verify-image.json",
                {"image": active_id, "served": True},
            )
        if record is not None:
            _move_latest(config, record["image"])
    except Exception as exc:
        if not served:
            raise
        print(f"Warning: verify image not updated: {exc}", file=sys.stderr)
    _switch_current(target)
    if record is not None:
        _write_json_atomic(
            target / ".verify-image.json",
            {"image": record["image"], "served": True},
        )


def record_assets(release):
    dist = release / "web/dist"
    expected = {
        file.relative_to(dist).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in dist.rglob("*")
        if file.is_file()
    }
    (release / ".assets.json").write_text(json.dumps(expected, sort_keys=True))


def observe(sha, url):
    def get(path):
        with urlopen(url + "/" + quote(path), timeout=4) as r:
            if r.status != 200:
                raise RuntimeError("Bad HTTP status")
            return r.read()

    if json.loads(get("api/health")) != {"status": "ok"}:
        raise RuntimeError("Bad health response")
    dist = RELEASES / sha / "web/dist"
    if sha == "legacy":
        if get("") != (dist / "index.html").read_bytes():
            raise RuntimeError("Legacy UI did not return")
        return
    if get("revision.txt").decode().strip() != sha:
        raise RuntimeError("Stale deployment")
    if get("") != (dist / "index.html").read_bytes():
        raise RuntimeError("Wrong web entry page")
    expected = json.loads((RELEASES / sha / ".assets.json").read_text())
    for name, digest in expected.items():
        if hashlib.sha256(get(name)).hexdigest() != digest:
            raise RuntimeError(f"Wrong asset: {name}")


def ready(sha):
    if busy() or head() != sha:
        return False
    return True


def main(action, *args):
    if action == "poll":
        sha = head()
        if sha == CURRENT.resolve(strict=True).name or busy():
            return
        runs = json.loads(
            run(
                "gh",
                "api",
                f"repos/{PROJECT}/actions/workflows/deploy.yml/runs?branch=master&event=push&head_sha={sha}",
                github=True,
            )
        )["workflow_runs"]
        run_id = approved(runs, sha)
        if run_id:
            prepare(sha, run_id)
            if prepare_image(sha):
                print(sha)
        return
    sha = args[0]
    if not SHA.fullmatch(sha) and sha != "legacy":
        raise ValueError("Invalid revision")
    if action == "check":
        observe(sha, args[1])
    elif action == "backup":
        backup(sha)
    elif action == "switch":
        switch(sha)
    elif action == "ready":
        print("ready" if ready(sha) else "defer")
    elif action == "sync":
        sync(sha)
    else:
        raise ValueError(action)


if __name__ == "__main__":
    main(*sys.argv[1:])
