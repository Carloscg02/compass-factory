from __future__ import annotations

import hashlib
import importlib.util
import io
import sqlite3
import subprocess
import tarfile
from contextlib import redirect_stdout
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
