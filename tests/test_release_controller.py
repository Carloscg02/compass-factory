from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sqlite3
import subprocess
import sys
import tarfile
import time
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import pytest

PREVIOUS = "a" * 40
CANDIDATE = "b" * 40
URL = "http://kband.test"


def load_script(name: str) -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


release = load_script("release")
controller = load_script("promote")


@pytest.mark.parametrize(
    "change",
    [
        {"head_sha": PREVIOUS},
        {"event": "pull_request"},
        {"head_branch": "feature"},
        {"head_repository": {"full_name": "other/repo"}},
    ],
)
def test_selects_successful_master_push_for_exact_repository_and_revision(
    change: dict, run: dict
) -> None:
    unrelated = {**run, "id": 43, **change}
    assert release.approved([unrelated, run], CANDIDATE) == "42"
    assert release.approved([unrelated], CANDIDATE) is None


@pytest.fixture
def run() -> dict:
    return {
        "id": 42,
        "head_sha": CANDIDATE,
        "event": "push",
        "head_branch": "master",
        "head_repository": {"full_name": release.PROJECT},
        "status": "completed",
        "conclusion": "success",
    }


@pytest.mark.parametrize("status,conclusion", [("in_progress", None), ("completed", "failure")])
def test_newer_matching_run_supersedes_old_success(
    status: str, conclusion: str | None, run: dict
) -> None:
    newer = {**run, "id": 43, "status": status, "conclusion": conclusion}
    assert release.approved([newer, run], CANDIDATE) is None


@pytest.fixture
def package(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "assets/index-app.js").write_text("app()")
    (dist / "index.html").write_text("kband")
    (dist / "revision.txt").write_text(CANDIDATE + "\n")
    bundle = tmp_path / "web.tgz"
    with tarfile.open(bundle, "w:gz") as archive:
        archive.add(dist, arcname=".")
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    (tmp_path / "web.sha256").write_text(f"{digest}  web.tgz\n")
    return tmp_path


def test_unpacks_verified_ui(package: Path) -> None:
    dest = package / "extracted"
    release.unpack(package, dest, CANDIDATE)
    assert (dest / "index.html").read_text() == "kband"
    assert (dest / "assets/index-app.js").read_text() == "app()"
    assert (dest / "revision.txt").read_text().strip() == CANDIDATE


def test_rejects_modified_archive_before_extraction(package: Path) -> None:
    with (package / "web.tgz").open("ab") as bundle:
        bundle.write(b"changed")
    dest = package / "extracted"
    with pytest.raises(ValueError, match="digest"):
        release.unpack(package, dest, CANDIDATE)
    assert not (dest / "index.html").exists()


def test_rejects_correctly_hashed_bundle_of_another_revision(package: Path) -> None:
    with pytest.raises(ValueError, match="Wrong or incomplete"):
        release.unpack(package, package / "extracted", PREVIOUS)


class Response(io.BytesIO):
    status = 200


@dataclass
class Host:
    broken_path: str | None = None
    requests: list[tuple[str, str]] = field(default_factory=list)
    services: list[tuple[str, ...]] = field(default_factory=list)

    def get(self, url: str, *, timeout: int) -> Response:
        assert url.startswith(URL + "/")
        path = url.removeprefix(URL + "/")
        sha = release.CURRENT.resolve().name
        self.requests.append((sha, path))
        if sha == CANDIDATE and path == self.broken_path:
            return Response(b'{"status":"starting"}' if path == "api/health" else b"old UI")
        if path == "api/health":
            return Response(b'{"status":"ok"}')
        return Response((release.CURRENT / "web/dist" / (path or "index.html")).read_bytes())


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    """Run both scripts locally with a real current symlink and a temporary task store."""
    host = Host()
    monkeypatch.setattr(controller, "URL", URL)
    monkeypatch.setattr(controller, "STATE", tmp_path)
    monkeypatch.setattr(controller.time, "sleep", lambda _: None)
    monkeypatch.setattr(release, "BASE", tmp_path)
    monkeypatch.setattr(release, "RELEASES", tmp_path / "releases")
    monkeypatch.setattr(release, "CURRENT", tmp_path / "current")
    monkeypatch.setattr(release, "DB", tmp_path / "factory.db")
    with sqlite3.connect(release.DB) as db:
        db.execute("CREATE TABLE tasks (status TEXT)")
    for sha in (PREVIOUS, CANDIDATE):
        root = release.RELEASES / sha
        dist = root / "web/dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "revision.txt").write_text(sha + "\n")
        (dist / "index.html").write_text(f"kband {sha}")
        (dist / "assets/index-app.js").write_text(f"// {sha}")
        release.record_assets(root)
        (root / ".ready").write_text("42")
    release.CURRENT.symlink_to(release.RELEASES / PREVIOUS)

    def git(command: str, action: str, *args: str) -> str:
        assert command == "git"
        return {"ls-remote": CANDIDATE, "branch": "feature"}[action]

    def helper(*args: str) -> str:
        output = io.StringIO()
        try:
            with redirect_stdout(output):
                release.main(*args)
        except RuntimeError as err:
            raise subprocess.CalledProcessError(1, args) from err
        return output.getvalue().strip()

    monkeypatch.setattr(release, "run", git)
    monkeypatch.setattr(release, "urlopen", host.get)
    monkeypatch.setattr(controller, "helper", helper)
    monkeypatch.setattr(controller, "services", lambda *args: host.services.append(args))
    return host


def test_busy_worker_is_never_stopped(host: Host) -> None:
    with sqlite3.connect(release.DB) as db:
        db.execute("INSERT INTO tasks VALUES ('RUNNING')")
    controller.promote(PREVIOUS, CANDIDATE)
    assert not host.services
    assert release.CURRENT.resolve().name == PREVIOUS
    assert not (controller.STATE / "pending").exists()
    assert not list((release.BASE / "snapshots").glob("*.db"))


def test_activates_and_observes_new_release_then_records_previous(host: Host) -> None:
    with sqlite3.connect(release.DB) as db:
        db.execute("INSERT INTO tasks VALUES ('DONE')")
    controller.promote(PREVIOUS, CANDIDATE)
    assert release.CURRENT.resolve().name == CANDIDATE
    assert (controller.STATE / "previous").read_text() == PREVIOUS
    assert not (controller.STATE / "blocked").exists()
    assert not (controller.STATE / "pending").exists()
    assert ("restart", *controller.SERVICES) in host.services
    assert ("start", controller.WORKER) in host.services
    assert (CANDIDATE, "api/health") in host.requests
    assert (CANDIDATE, "assets/index-app.js") in host.requests
    (snapshot,) = (release.BASE / "snapshots").glob("*.db")
    with sqlite3.connect(snapshot) as copy:
        assert copy.execute("SELECT status FROM tasks").fetchall() == [("DONE",)]


@pytest.mark.parametrize("broken", ["api/health", "revision.txt", "", "assets/index-app.js"])
def test_failed_observation_restores_previous_and_blocks_retry(host: Host, broken: str) -> None:
    host.broken_path = broken
    with pytest.raises(subprocess.CalledProcessError):
        controller.promote(PREVIOUS, CANDIDATE)
    assert (CANDIDATE, broken) in host.requests
    assert release.CURRENT.resolve().name == PREVIOUS
    assert (PREVIOUS, "assets/index-app.js") in host.requests
    assert ("start", controller.WORKER) in host.services
    assert (controller.STATE / "blocked").read_text() == CANDIDATE
    assert not (controller.STATE / "pending").exists()

    host.broken_path = None
    host.services.clear()
    controller.promote(PREVIOUS, CANDIDATE)
    assert not host.services
    assert release.CURRENT.resolve().name == PREVIOUS


def test_rollback_if_disk_and_served_javascript_both_differ_from_manifest(host: Host) -> None:
    (release.RELEASES / CANDIDATE / "web/dist/assets/index-app.js").write_text("changed()")
    with pytest.raises(subprocess.CalledProcessError):
        controller.promote(PREVIOUS, CANDIDATE)
    assert release.CURRENT.resolve().name == PREVIOUS
    assert (controller.STATE / "blocked").read_text() == CANDIDATE


def test_each_service_must_be_active(monkeypatch: pytest.MonkeyPatch) -> None:
    def systemctl(*args: str) -> str:
        if args == ("systemctl", "is-active", "compass-telegram"):
            raise subprocess.CalledProcessError(3, args)
        return "active"

    monkeypatch.setattr(controller, "call", systemctl)
    with pytest.raises(subprocess.CalledProcessError):
        controller.services("is-active", controller.WORKER, *controller.SERVICES)


def test_missing_js_rolls_back_even_when_real_http_returns_200(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from urllib.request import urlopen

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            root = release.CURRENT / "web/dist"
            file = root / self.path.lstrip("/")
            if self.path == "/api/health":
                data = b'{"status":"ok"}'
            else:
                data = (file if file.is_file() else root / "index.html").read_bytes()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setattr(controller, "URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setattr(release, "urlopen", urlopen)
        (release.RELEASES / CANDIDATE / "web/dist/assets/index-app.js").unlink()
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with pytest.raises(subprocess.CalledProcessError, match="check") as error:
                controller.promote(PREVIOUS, CANDIDATE)
            assert "Wrong asset" in str(error.value.__cause__)
            assert release.CURRENT.resolve().name == PREVIOUS
            assert (controller.STATE / "blocked").read_text() == CANDIDATE
            release.observe(PREVIOUS, controller.URL)
        finally:
            server.shutdown()
            thread.join()


def test_sync_refreshes_backlog_after_fast_forward_non_fatally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    (repo / "docs" / "brain").mkdir(parents=True)
    (repo / "docs" / "brain" / "backlog.md").write_text("# Backlog\n", encoding="utf-8")
    current = tmp_path / "current"
    factory_bin = current / ".venv" / "bin" / "factory"
    factory_bin.parent.mkdir(parents=True)
    factory_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    db = tmp_path / "factory.db"
    db.write_text("", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    global_cfg = home / "factory.yaml"
    global_cfg.write_text("web: {}\n", encoding="utf-8")

    monkeypatch.setattr(release, "HOME", home)
    monkeypatch.setattr(release, "REPO", repo)
    monkeypatch.setattr(release, "CURRENT", current)
    monkeypatch.setattr(release, "DB", db)

    calls: list[tuple[tuple[str, ...], Path]] = []

    def fake_run(*args: object, cwd: Path = repo, **_kwargs: object) -> str:
        str_args = tuple(str(a) for a in args)
        calls.append((str_args, cwd))
        if str_args[:3] == ("git", "branch", "--show-current"):
            return "master"
        if str_args[:2] == ("git", "status"):
            return ""
        if str_args[:2] == ("git", "merge"):
            return ""
        if str_args[:2] == ("git", "rev-parse"):
            return CANDIDATE
        if str_args[0] == str(factory_bin):
            return "Imported 0 item(s) and updated 1 item(s)"
        raise AssertionError(f"Unexpected call: {str_args}")

    monkeypatch.setattr(release, "run", fake_run)
    release.sync(CANDIDATE)

    backlog_calls = [c for c, _ in calls if c[0] == str(factory_bin)]
    assert len(backlog_calls) == 1
    assert backlog_calls[0] == (
        str(factory_bin),
        "backlog",
        "import",
        "--repo",
        str(repo),
        "--db",
        str(db),
        "--global-config",
        str(global_cfg),
    )

    # Failure in backlog import must not abort release sync
    def failing_backlog_run(*args: object, cwd: Path = repo, **_kwargs: object) -> str:
        str_args = tuple(str(a) for a in args)
        if str_args[0] == str(factory_bin):
            raise subprocess.CalledProcessError(1, str_args)
        return fake_run(*args, cwd=cwd)

    monkeypatch.setattr(release, "run", failing_backlog_run)
    release.sync(CANDIDATE)


IMAGE_A = "sha256:" + "a" * 64
IMAGE_B = "sha256:" + "b" * 64
IMAGE_CONFIG = {
    "docker_host": "unix:///run/user/1000/docker.sock",
    "base": "compass-factory-verify-base:latest",
    "image": "compass-factory-verify:latest",
}


def write_image_config(data: object | str) -> None:
    text = data if isinstance(data, str) else json.dumps(data)
    (release.BASE / "verify-image.json").write_text(text, encoding="utf-8")


def add_image_version_files(sha: str = CANDIDATE) -> None:
    root = release.RELEASES / sha
    (root / "docker").mkdir(exist_ok=True)
    (root / "scripts").mkdir(exist_ok=True)
    (root / "docker" / "compass-harness.json").write_text("{}", encoding="utf-8")
    (root / "scripts" / "verify_image.py").write_text("# script\n", encoding="utf-8")


def write_image_record(sha: str, image: str, served: bool) -> None:
    path = release.RELEASES / sha / ".verify-image.json"
    path.write_text(json.dumps({"image": image, "served": served}), encoding="utf-8")


def read_image_record(sha: str) -> dict | None:
    path = release.RELEASES / sha / ".verify-image.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def approved_run(sha: str = CANDIDATE) -> dict:
    return {
        "id": 42,
        "head_sha": sha,
        "event": "push",
        "head_branch": "master",
        "head_repository": {"full_name": release.PROJECT},
        "status": "completed",
        "conclusion": "success",
    }


def install_poll_run(
    monkeypatch: pytest.MonkeyPatch,
    results: list[object] | None = None,
) -> list[tuple[tuple[str, ...], dict]]:
    calls: list[tuple[tuple[str, ...], dict]] = []
    script_results = list(results or [IMAGE_A])

    def fake_run(*args: object, **kwargs: object) -> str:
        str_args = tuple(str(a) for a in args)
        calls.append((str_args, dict(kwargs)))
        if str_args[:2] == ("git", "ls-remote"):
            return CANDIDATE
        if str_args[:2] == ("gh", "api"):
            return json.dumps({"workflow_runs": [approved_run()]})
        if str_args[0] == sys.executable and "verify_image.py" in " ".join(str_args):
            result = script_results.pop(0) if script_results else IMAGE_A
            if isinstance(result, Exception):
                raise result
            return str(result)
        raise AssertionError(f"Unexpected call: {str_args}")

    monkeypatch.setattr(release, "run", fake_run)
    return calls


def test_poll_without_image_config_keeps_existing_delivery(
    host: Host, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = install_poll_run(monkeypatch)
    release.main("poll")
    captured = capsys.readouterr()
    assert captured.out == CANDIDATE + "\n"
    assert captured.err == ""
    script_calls = [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not script_calls
    assert not (release.RELEASES / CANDIDATE / ".image-attempt").exists()
    assert not (release.RELEASES / CANDIDATE / ".verify-image.json").exists()
    assert not list(release.BASE.glob("*verify-image*"))


def test_poll_prepares_image_after_ready_and_prints_only_sha(
    host: Host, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_image_config(IMAGE_CONFIG)
    add_image_version_files()
    calls = install_poll_run(monkeypatch)

    release.main("poll")

    captured = capsys.readouterr()
    assert captured.out == CANDIDATE + "\n"
    assert captured.err == ""
    script_calls = [(c, k) for c, k in calls if "verify_image.py" in " ".join(c)]
    assert len(script_calls) == 1
    args, kwargs = script_calls[0]
    expected_script = release.RELEASES / CANDIDATE / "scripts" / "verify_image.py"
    assert args[:3] == (sys.executable, "-I", str(expected_script))
    assert args[3:] == (
        "prepare",
        "--revision",
        CANDIDATE,
        "--repo",
        str(release.REPO),
        "--base",
        IMAGE_CONFIG["base"],
        "--image",
        IMAGE_CONFIG["image"],
    )
    assert kwargs == {
        "github": True,
        "timeout": 750,
        "docker_host": IMAGE_CONFIG["docker_host"],
    }
    assert read_image_record(CANDIDATE) == {"image": IMAGE_A, "served": False}
    assert not (release.RELEASES / CANDIDATE / ".image-attempt").exists()


def test_poll_skips_image_step_for_version_without_fixture_and_script(
    host: Host, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_image_config(IMAGE_CONFIG)
    calls = install_poll_run(monkeypatch)
    release.main("poll")
    captured = capsys.readouterr()
    assert captured.out == CANDIDATE + "\n"
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not (release.RELEASES / CANDIDATE / ".image-attempt").exists()


@pytest.mark.parametrize(
    "config",
    [
        "{",
        {"docker_host": "tcp://127.0.0.1:2375", "base": "base", "image": "img"},
        {"docker_host": "unix:///run/user/1000/docker.sock", "base": "base"},
        {**IMAGE_CONFIG, "extra": "x"},
    ],
)
def test_invalid_image_config_stops_preparation_with_clear_error(
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    config: object,
) -> None:
    write_image_config(config)
    add_image_version_files()
    calls = install_poll_run(monkeypatch)
    with pytest.raises(ValueError, match="verify-image.json"):
        release.main("poll")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not (release.RELEASES / CANDIDATE / ".image-attempt").exists()


def test_poll_image_failure_waits_30_minutes_without_rebuilding_version(
    host: Host, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_image_config(IMAGE_CONFIG)
    add_image_version_files()
    failure = subprocess.CalledProcessError(1, ["verify_image.py"])
    calls = install_poll_run(monkeypatch, [failure])

    with pytest.raises(subprocess.CalledProcessError):
        release.prepare_image(CANDIDATE)
    marker = release.RELEASES / CANDIDATE / ".image-attempt"
    assert marker.is_file()
    assert read_image_record(CANDIDATE) is None
    capsys.readouterr()

    calls.clear()
    assert release.prepare_image(CANDIDATE) is False
    captured = capsys.readouterr()
    assert "deferred" in captured.err
    assert captured.out == ""
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]

    calls.clear()
    release.main("poll")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "deferred" in captured.err
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not any("fetch" in c or "uv" in " ".join(c) for c, _ in calls)
    assert marker.is_file()

    script_results = [IMAGE_B]
    calls = install_poll_run(monkeypatch, script_results)
    marker.write_text(f"{time.time() - 1801}\n", encoding="utf-8")
    assert release.prepare_image(CANDIDATE) is True
    assert read_image_record(CANDIDATE) == {"image": IMAGE_B, "served": False}
    assert not marker.exists()
    assert len([c for c, _ in calls if "verify_image.py" in " ".join(c)]) == 1


def test_poll_defers_after_interrupted_attempt_marker(
    host: Host, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_image_config(IMAGE_CONFIG)
    add_image_version_files()
    marker = release.RELEASES / CANDIDATE / ".image-attempt"
    marker.write_text(f"{time.time()}\n", encoding="utf-8")
    calls = install_poll_run(monkeypatch)
    assert release.prepare_image(CANDIDATE) is False
    captured = capsys.readouterr()
    assert "deferred" in captured.err
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert marker.is_file()


def test_poll_rejects_contaminated_script_stdout(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_image_config(IMAGE_CONFIG)
    add_image_version_files()
    install_poll_run(monkeypatch, ["warning\n" + IMAGE_A])
    with pytest.raises(RuntimeError, match="Invalid verification image ID"):
        release.prepare_image(CANDIDATE)
    assert (release.RELEASES / CANDIDATE / ".image-attempt").is_file()
    assert read_image_record(CANDIDATE) is None


def test_run_passes_only_configured_docker_host_and_keeps_default_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[tuple[str, ...], dict]] = []

    def fake_check_output(
        args: tuple[str, ...], *, cwd: object, env: dict, text: bool, timeout: int
    ) -> str:
        captured.append((args, dict(env)))
        assert text is True
        return " value \n"

    monkeypatch.setattr(release.subprocess, "check_output", fake_check_output)
    monkeypatch.setenv("GH_TOKEN", "SECRET-GH")
    monkeypatch.setenv("GITHUB_TOKEN", "SECRET-GITHUB")
    monkeypatch.setenv("DOCKER_HOST", "unix:///ambient.sock")

    assert release.run("git", "status") == "value"
    args, env = captured[-1]
    assert set(env) == {"HOME", "PATH", "GIT_TERMINAL_PROMPT", "LANG"}

    assert (
        release.run("docker", "image", "inspect", "x", docker_host=IMAGE_CONFIG["docker_host"])
        == "value"
    )
    _, env = captured[-1]
    assert env["DOCKER_HOST"] == IMAGE_CONFIG["docker_host"]
    assert "SECRET-GH" not in json.dumps(env)
    assert "SECRET-GITHUB" not in json.dumps(env)
    assert "GH_TOKEN" not in env and "GITHUB_TOKEN" not in env

    assert (
        release.run("gh", "api", "x", github=True, docker_host=IMAGE_CONFIG["docker_host"])
        == "value"
    )
    _, env = captured[-1]
    assert env["DOCKER_HOST"] == IMAGE_CONFIG["docker_host"]
    assert env["GH_TOKEN"] == "SECRET-GH"
    assert env["GITHUB_TOKEN"] == "SECRET-GITHUB"


class FakeDocker:
    def __init__(self, tags: dict[str, str], images: set[str], events: list | None = None) -> None:
        self.tags = dict(tags)
        self.images = set(images)
        self.calls: list[tuple[tuple[str, ...], dict]] = []
        self.fail = False
        self.fail_tags: set[str] = set()
        self.events = events if events is not None else []

    def resolve(self, ref: str) -> str | None:
        if ref in self.tags:
            return self.tags[ref]
        if ref in self.images:
            return ref
        return None

    def __call__(self, *args: object, **kwargs: object) -> str:
        str_args = tuple(str(a) for a in args)
        self.calls.append((str_args, dict(kwargs)))
        self.events.append(("docker", str_args))
        if self.fail:
            raise subprocess.CalledProcessError(1, str_args)
        if str_args[:3] == ("docker", "image", "inspect"):
            ref = str_args[3]
            image_id = self.resolve(ref)
            if image_id is None:
                raise subprocess.CalledProcessError(1, str_args)
            return json.dumps([{"Id": image_id}])
        if str_args[:2] == ("docker", "tag"):
            src, dst = str_args[2], str_args[3]
            image_id = self.resolve(src)
            if image_id is None or dst in self.fail_tags:
                raise subprocess.CalledProcessError(1, str_args)
            self.tags[dst] = image_id
            return ""
        raise AssertionError(f"Unexpected docker call: {str_args}")


def enable_image_integration(
    host: Host, monkeypatch: pytest.MonkeyPatch, tags: dict[str, str]
) -> FakeDocker:
    write_image_config(IMAGE_CONFIG)
    original_git = release.run
    events: list = []

    def dispatch(*args: object, **kwargs: object) -> str:
        if args and args[0] == "docker":
            return fake(*args, **kwargs)
        return original_git(*args)

    fake = FakeDocker(tags, {IMAGE_A, IMAGE_B}, events)

    def services(*args: str) -> None:
        events.append(("service", args))
        host.services.append(args)

    monkeypatch.setattr(release, "run", dispatch)
    monkeypatch.setattr(controller, "services", services)
    monkeypatch.setattr(controller, "verify", lambda sha: None)
    return fake


def test_switch_activates_image_saves_previous_and_marks_records(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})

    controller.promote(PREVIOUS, CANDIDATE)

    assert release.CURRENT.resolve().name == CANDIDATE
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_B
    assert fake.tags["compass-factory-verify:previous"] == IMAGE_A
    assert read_image_record(PREVIOUS) == {"image": IMAGE_A, "served": True}
    assert read_image_record(CANDIDATE) == {"image": IMAGE_B, "served": True}
    first_tag = next(
        i
        for i, event in enumerate(fake.events)
        if event[0] == "docker" and event[1][:2] == ("docker", "tag")
    )
    stop_worker = fake.events.index(("service", ("stop", controller.WORKER)))
    assert stop_worker < first_tag
    assert all(
        kwargs.get("docker_host") == IMAGE_CONFIG["docker_host"]
        for args, kwargs in fake.calls
        if args and args[0] == "docker"
    )
    for directory in (release.RELEASES / PREVIOUS, release.RELEASES / CANDIDATE):
        assert not list(directory.glob(".*.tmp"))


def test_failed_observation_rolls_back_image_even_for_prespec_previous(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    host.broken_path = "api/health"

    with pytest.raises(subprocess.CalledProcessError):
        controller.promote(PREVIOUS, CANDIDATE)

    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert fake.tags["compass-factory-verify:previous"] == IMAGE_B
    assert read_image_record(PREVIOUS) == {"image": IMAGE_A, "served": True}
    assert (controller.STATE / "blocked").read_text() == CANDIDATE


def test_interruption_between_image_and_link_recovers_version_and_image(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    real_switch_current = release._switch_current
    attempts = {"count": 0}

    def flaky_switch_current(target: Path) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("interrupted before link")
        real_switch_current(target)

    monkeypatch.setattr(release, "_switch_current", flaky_switch_current)
    with pytest.raises((subprocess.CalledProcessError, RuntimeError)):
        controller.promote(PREVIOUS, CANDIDATE)

    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert (controller.STATE / "blocked").read_text() == CANDIDATE
    assert not (controller.STATE / "pending").exists()


def test_pending_restore_after_crash_between_image_and_link(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(PREVIOUS, IMAGE_A, served=True)
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(
        host,
        monkeypatch,
        {"compass-factory-verify:latest": IMAGE_B, "compass-factory-verify:previous": IMAGE_A},
    )
    (controller.STATE / "pending").write_text(json.dumps([PREVIOUS, CANDIDATE]), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["promote.py"])

    controller.main()

    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert fake.tags["compass-factory-verify:previous"] == IMAGE_B
    assert not (controller.STATE / "pending").exists()
    assert (controller.STATE / "blocked").read_text() == CANDIDATE
    assert ("start", controller.WORKER) in host.services


def test_docker_down_during_advance_prevents_activating_release(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    fake.fail = True

    with pytest.raises((subprocess.CalledProcessError, RuntimeError)):
        controller.promote(PREVIOUS, CANDIDATE)

    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert read_image_record(PREVIOUS) is None
    assert (controller.STATE / "blocked").read_text() == CANDIDATE
    assert ("start", controller.WORKER) in host.services


def test_docker_down_during_return_recovers_version_with_image_warning(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(PREVIOUS, IMAGE_A, served=True)
    write_image_record(CANDIDATE, IMAGE_B, served=True)
    fake = enable_image_integration(
        host,
        monkeypatch,
        {"compass-factory-verify:latest": IMAGE_B, "compass-factory-verify:previous": IMAGE_A},
    )
    release.CURRENT.unlink()
    release.CURRENT.symlink_to(release.RELEASES / CANDIDATE)
    fake.fail = True

    errors = io.StringIO()
    with redirect_stderr(errors):
        controller.restore(PREVIOUS, CANDIDATE)

    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_B
    assert "image not updated" in errors.getvalue()
    assert ("restart", *controller.SERVICES) in host.services
    assert ("start", controller.WORKER) in host.services
    assert read_image_record(PREVIOUS) == {"image": IMAGE_A, "served": True}


def test_invalid_config_stops_advance_but_return_recovers_version(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    write_image_config({"docker_host": "tcp://127.0.0.1:2375", "base": "b", "image": "i"})

    with pytest.raises(ValueError, match="verify-image.json"):
        release.switch(CANDIDATE)
    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert read_image_record(CANDIDATE) == {"image": IMAGE_B, "served": False}

    write_image_record(PREVIOUS, IMAGE_A, served=True)
    release.CURRENT.unlink()
    release.CURRENT.symlink_to(release.RELEASES / CANDIDATE)
    errors = io.StringIO()
    with redirect_stderr(errors):
        release.switch(PREVIOUS)
    assert release.CURRENT.resolve().name == PREVIOUS
    assert "image not updated" in errors.getvalue()


@pytest.mark.parametrize("layout", ["broken-symlink", "live-symlink", "directory"])
def test_present_nonregular_image_config_fails_instead_of_disabling(
    host: Host,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    layout: str,
) -> None:
    path = release.BASE / "verify-image.json"
    if layout == "directory":
        path.mkdir()
    elif layout == "broken-symlink":
        path.symlink_to(tmp_path / "missing.json")
    else:
        target = tmp_path / "real.json"
        target.write_text(json.dumps(IMAGE_CONFIG), encoding="utf-8")
        path.symlink_to(target)
    add_image_version_files()
    calls = install_poll_run(monkeypatch)
    with pytest.raises(ValueError, match="verify-image.json"):
        release.main("poll")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not (release.RELEASES / CANDIDATE / ".image-attempt").exists()


def test_switch_rejects_broken_symlink_config_without_moving_current(
    host: Host, tmp_path: Path
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    (release.BASE / "verify-image.json").symlink_to(tmp_path / "missing.json")
    with pytest.raises(ValueError, match="verify-image.json"):
        release.switch(CANDIDATE)
    assert release.CURRENT.resolve().name == PREVIOUS
    assert read_image_record(CANDIDATE) == {"image": IMAGE_B, "served": False}


@pytest.mark.parametrize(
    ("base", "image"),
    [
        ("compass-factory-verify", "compass-factory-verify:latest"),
        ("img:latest", "img"),
    ],
)
def test_poll_rejects_base_equal_to_image(
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    base: str,
    image: str,
) -> None:
    write_image_config({**IMAGE_CONFIG, "base": base, "image": image})
    add_image_version_files()
    calls = install_poll_run(monkeypatch)
    with pytest.raises(ValueError, match="verify-image.json"):
        release.main("poll")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not (release.RELEASES / CANDIDATE / ".image-attempt").exists()


def test_switch_rejects_base_equal_to_image_without_mutating_tags(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    write_image_config(
        {
            **IMAGE_CONFIG,
            "base": "compass-factory-verify",
            "image": "compass-factory-verify:latest",
        }
    )
    with pytest.raises(ValueError, match="verify-image.json"):
        release.switch(CANDIDATE)
    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert "compass-factory-verify:previous" not in fake.tags
    assert read_image_record(CANDIDATE) == {"image": IMAGE_B, "served": False}


@pytest.mark.parametrize(
    "layout",
    ["fixture-only", "script-only", "symlink-fixture", "directory-script"],
)
def test_poll_and_switch_reject_incomplete_or_nonregular_image_version_files(
    host: Host,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    layout: str,
) -> None:
    write_image_config(IMAGE_CONFIG)
    root = release.RELEASES / CANDIDATE
    (root / "docker").mkdir(exist_ok=True)
    (root / "scripts").mkdir(exist_ok=True)
    fixture = root / "docker" / "compass-harness.json"
    script = root / "scripts" / "verify_image.py"
    if layout == "fixture-only":
        fixture.write_text("{}", encoding="utf-8")
    elif layout == "script-only":
        script.write_text("# script\n", encoding="utf-8")
    elif layout == "symlink-fixture":
        fixture.write_text("{}", encoding="utf-8")
        script.write_text("# script\n", encoding="utf-8")
        external = tmp_path / "external-fixture.json"
        external.write_text("{}", encoding="utf-8")
        fixture.unlink()
        fixture.symlink_to(external)
    else:
        fixture.write_text("{}", encoding="utf-8")
        script.mkdir()
    calls = install_poll_run(monkeypatch)
    with pytest.raises(ValueError, match="[Ii]ncomplete|verify image"):
        release.main("poll")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not (root / ".image-attempt").exists()
    assert read_image_record(CANDIDATE) is None
    with pytest.raises(ValueError, match="[Ii]ncomplete|verify image"):
        release.switch(CANDIDATE)
    assert release.CURRENT.resolve().name == PREVIOUS


def test_switch_accepts_historical_release_without_image_files(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_image_config(IMAGE_CONFIG)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    release.switch(CANDIDATE)
    assert release.CURRENT.resolve().name == CANDIDATE
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert read_image_record(CANDIDATE) is None
    assert not list(release.BASE.glob(".next-*"))


def test_interruption_after_current_replace_recovers_through_pending(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_image_version_files()
    write_image_record(PREVIOUS, IMAGE_A, served=True)
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    (controller.STATE / "pending").write_text(json.dumps([PREVIOUS, CANDIDATE]), encoding="utf-8")
    real_write = release._write_json_atomic

    def fail_after_link(path: Path, payload: dict) -> None:
        if (
            path == release.RELEASES / CANDIDATE / ".verify-image.json"
            and payload.get("served") is True
        ):
            raise RuntimeError("interrupted after link replace")
        real_write(path, payload)

    monkeypatch.setattr(release, "_write_json_atomic", fail_after_link)
    with pytest.raises(RuntimeError, match="interrupted after link replace"):
        release.switch(CANDIDATE)
    assert release.CURRENT.resolve().name == CANDIDATE
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_B
    assert read_image_record(CANDIDATE) == {"image": IMAGE_B, "served": False}
    assert not list(release.BASE.glob(".next-*"))

    monkeypatch.setattr(release, "_write_json_atomic", real_write)
    monkeypatch.setattr(sys, "argv", ["promote.py"])
    controller.main()

    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert fake.tags["compass-factory-verify:previous"] == IMAGE_B
    assert not (controller.STATE / "pending").exists()
    assert (controller.STATE / "blocked").read_text() == CANDIDATE
    assert ("start", controller.WORKER) in host.services


def test_switch_current_cleans_orphan_next_links_before_replace(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    orphan = release.BASE / ".next-12345"
    orphan.symlink_to(release.RELEASES / CANDIDATE)
    real_replace = Path.replace

    def fail_replace(self: Path, target: Path) -> Path:
        if target == release.CURRENT:
            raise RuntimeError("interrupted before replace")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(RuntimeError, match="interrupted before replace"):
        release._switch_current(release.RELEASES / CANDIDATE)
    assert release.CURRENT.resolve().name == PREVIOUS
    assert not list(release.BASE.glob(".next-*"))

    monkeypatch.setattr(Path, "replace", real_replace)
    release._switch_current(release.RELEASES / CANDIDATE)
    assert release.CURRENT.resolve().name == CANDIDATE
    assert not list(release.BASE.glob(".next-*"))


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
    assert release._canonical_ref(raw) == expected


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
def test_poll_rejects_canonical_image_reference_collisions(
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    base: str,
    image: str,
    message: str,
) -> None:
    write_image_config({**IMAGE_CONFIG, "base": base, "image": image})
    add_image_version_files()
    calls = install_poll_run(monkeypatch)
    with pytest.raises(ValueError, match="verify-image.json") as error:
        release.main("poll")
    assert message in str(error.value)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert not [c for c, _ in calls if "verify_image.py" in " ".join(c)]
    assert not (release.RELEASES / CANDIDATE / ".image-attempt").exists()


@pytest.mark.parametrize(
    ("base", "image"),
    [
        ("demo", "docker.io/library/demo:latest"),
        ("org/app", "docker.io/org/app:latest"),
        ("demo:previous", "demo:latest"),
        ("docker.io/library/demo:previous", "demo:latest"),
        ("docker.io/demo", "demo:latest"),
        ("docker.io/demo:previous", "demo:latest"),
        ("index.docker.io/library/demo", "demo:latest"),
        ("index.docker.io/demo", "demo:latest"),
        ("compass-factory-verify-base:latest", "compass-factory-verify:previous"),
    ],
)
def test_switch_rejects_canonical_image_reference_collisions_without_mutating_tags(
    host: Host, monkeypatch: pytest.MonkeyPatch, base: str, image: str
) -> None:
    add_image_version_files()
    write_image_record(CANDIDATE, IMAGE_B, served=False)
    fake = enable_image_integration(host, monkeypatch, {"compass-factory-verify:latest": IMAGE_A})
    write_image_config({**IMAGE_CONFIG, "base": base, "image": image})
    with pytest.raises(ValueError, match="verify-image.json"):
        release.switch(CANDIDATE)
    assert release.CURRENT.resolve().name == PREVIOUS
    assert fake.tags["compass-factory-verify:latest"] == IMAGE_A
    assert "compass-factory-verify:previous" not in fake.tags
    assert read_image_record(CANDIDATE) == {"image": IMAGE_B, "served": False}


@pytest.mark.parametrize(
    ("base", "image"),
    [
        ("compass-factory-verify-base:latest", "compass-factory-verify:latest"),
        ("docker.io/demo-base", "docker.io/demo:latest"),
        ("index.docker.io/library/demo-base", "demo:latest"),
    ],
)
def test_image_config_accepts_distinct_legitimate_references(
    host: Host, base: str, image: str
) -> None:
    config = {**IMAGE_CONFIG, "base": base, "image": image}
    write_image_config(config)
    assert release.image_config() == config
