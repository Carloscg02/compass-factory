"""The jail tried from inside with a plain shell, not a well-behaved agent (CA-5)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from compass_factory.adapters import chat_agents, chat_home
from compass_factory.adapters.chat_agents import jail, opencode_agent, prepare_opencode

needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")


def inside(tmp_path: Path, script: str) -> tuple[str, Path, Path]:
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    (repo / "a.txt").write_text("original")
    argv = jail(Path("/usr/bin/bash"), ["-c", script], repo=repo, home=home)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False)
    return done.stdout, repo, home


@needs_bwrap
def test_repo_cannot_be_changed(tmp_path):
    script = "cat a.txt; echo x > a.txt; echo x > b.txt; rm -f a.txt; chmod 777 a.txt; mv a.txt c"
    out, repo, _ = inside(tmp_path, script)
    assert out.startswith("original")
    assert [path.name for path in repo.iterdir()] == ["a.txt"]
    assert (repo / "a.txt").read_text() == "original"


@needs_bwrap
def test_server_files_env_and_processes_are_invisible(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRETO_DEL_SERVIDOR", "visible")
    secret = tmp_path / "fuera.txt"
    secret.write_text("contenido-privado")
    out, _, home = inside(
        tmp_path,
        f"cat {secret}; ls {Path.home()}; ls /mnt /root /opt /srv /var; env;"
        "ls /proc | grep -c '^[0-9]'; echo nota > ~/nota",
    )
    assert "contenido-privado" not in out
    assert "SECRETO_DEL_SERVIDOR" not in out
    assert str(Path.home()) not in out
    assert int(out.strip().splitlines()[-1]) < 8
    assert (home / "nota").read_text() == "nota\n"


def test_opencode_is_launched_read_only_without_server_env(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    launch = opencode_agent(Path("/usr/bin/true"), tmp_path / "home", tmp_path / "no").launch(
        tmp_path
    )
    assert "--clearenv" in launch.argv and launch.env == {}
    config = json.loads(launch.argv[launch.argv.index("OPENCODE_CONFIG_CONTENT") + 1])
    assert config["permission"]["*"] == "deny"
    # A repository could otherwise bring plugins, which are code, or looser permissions.
    assert launch.argv[launch.argv.index("OPENCODE_DISABLE_PROJECT_CONFIG") + 1] == "1"
    assert "edit" not in config["permission"] and "bash" not in config["permission"]
    assert config["permission"]["webfetch"] == config["permission"]["websearch"] == "allow"
    assert launch.argv[launch.argv.index("OPENCODE_ENABLE_EXA") + 1] == "1"


@pytest.fixture
def bwrap_for_argv(monkeypatch):
    """These tests only inspect launch arguments, never execute the sandbox."""
    which = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda name: "/usr/bin/bwrap" if name == "bwrap" else which(name)
    )


@pytest.mark.usefixtures("bwrap_for_argv")
def test_opencode_closes_its_own_server_and_has_another_home_when_told(tmp_path):
    """With the web it could read there its account, and every thread, as one more page."""
    home, own = tmp_path / "home", tmp_path / "own"
    own.mkdir()
    agent = opencode_agent(Path("/usr/bin/true"), home, tmp_path / "no")
    first, second = agent.launch(tmp_path, own).argv, agent.launch(tmp_path).argv
    keys = [argv[argv.index("OPENCODE_SERVER_PASSWORD") + 1] for argv in (first, second)]
    assert len(keys[0]) >= 32 and keys[0] != keys[1]
    assert f"--bind {own} /home/agent" in " ".join(first) and str(home) not in first
    assert f"--bind {home} /home/agent" in " ".join(second)


@pytest.mark.usefixtures("bwrap_for_argv")
def test_the_other_home_of_opencode_follows_what_the_person_configures(tmp_path):
    home, own, name = tmp_path / "home", tmp_path / "own", ".opencode/opencode.jsonc"
    home.mkdir()
    own.mkdir()
    agent = opencode_agent(Path("/usr/bin/true"), home, tmp_path / "no")
    chat_home.write(home, name, '{"provider": {}}')
    agent.launch(tmp_path, own)
    assert (own / name).read_text() == '{"provider": {}}'
    chat_home.remove(home, name)
    agent.launch(tmp_path, own)
    assert not (own / name).exists()


def test_opencode_works_in_a_copy_without_asking_and_without_server_env(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    copy, home, own = tmp_path / "copy", tmp_path / "home", tmp_path / "own"
    copy.mkdir()
    own.mkdir()
    launch = opencode_agent(Path("/usr/bin/true"), home, tmp_path / "no").works(copy, own)
    assert "--clearenv" in launch.argv and launch.env == {}
    config = json.loads(launch.argv[launch.argv.index("OPENCODE_CONFIG_CONTENT") + 1])
    assert config["permission"] == {"*": "allow", "question": "deny"}
    assert launch.argv[launch.argv.index("OPENCODE_DISABLE_PROJECT_CONFIG") + 1] == "1"


def test_nothing_that_is_left_in_the_home_of_opencode_stops_the_chat(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    home = tmp_path / "home"
    agent = opencode_agent(Path("/usr/bin/true"), home, tmp_path / "no")
    config = home / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    with open(config, "w") as file:
        file.truncate(200 * 1024**3)
    assert not agent.billed()
    config.unlink()
    os.mkfifo(config)
    assert not agent.billed()
    config.unlink()
    config.write_text('{"provider": {}}')
    assert agent.billed()
    # The one of a copy says nothing of the rest, and gets what the operator had configured.
    own = tmp_path / "own"
    own.mkdir()
    chat_home.write(home, ".local/share/opencode/auth.json", '{"una": "cuenta"}')
    agent.share(own)
    argv = " ".join(agent.works(tmp_path, own).argv)
    assert f"--bind {own} /home/agent" in argv and f"--bind {home} " not in argv
    assert (own / ".local/share/opencode/auth.json").read_text() == '{"una": "cuenta"}'
    assert (own / ".config/opencode/opencode.json").read_text() == '{"provider": {}}'


@needs_bwrap
def test_whoever_works_writes_in_its_copy_and_in_nothing_else(tmp_path):
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    script = (
        "echo a > /repo/a; echo b > /etc/b; echo c > /usr/c; echo d > /run/agent;"
        "ls /run/tools; command -v uv; echo $PATH"
    )
    argv = jail(Path("/usr/bin/bash"), ["-c", script], repo=repo, home=home, write=True)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    assert (repo / "a").read_text() == "a\n" and done.stderr.count("Read-only") >= 2
    assert not Path("/etc/b").exists() and not Path("/usr/c").exists()
    assert "/home/agent/.local/bin" in done.stdout
    assert ("/run/tools/uv" in done.stdout) == bool(shutil.which("uv"))


def test_without_bwrap_no_agent_is_launched(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(RuntimeError, match="bwrap"):
        jail(Path("/usr/bin/true"), [], repo=tmp_path, home=tmp_path)


def fake_tools(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """An opencode that only knows its version and an npm that records how it was called."""
    tools = tmp_path / "tools"
    tools.mkdir()
    opencode, record = tools / "opencode", tmp_path / "npm-calls"
    opencode.write_text("#!/bin/sh\necho 9.9.9\n")
    npm = tools / "npm"
    npm.write_text(
        f'#!/bin/sh\nenv >> {record}\necho "ARGS $*" >> {record}\n'
        'echo \'{"dependencies":{"@opencode-ai/plugin":"9.9.9"}}\' > "$2/package.json"\n'
    )
    opencode.chmod(0o755)
    npm.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    return opencode, record


def test_preparing_opencode_uses_nothing_the_agent_can_write(tmp_path, monkeypatch):
    opencode, record = fake_tools(tmp_path, monkeypatch)
    monkeypatch.setenv("COMPASS_CHAT_TOKEN", "token-secreto")
    home, prepared = tmp_path / "agent-home", tmp_path / "prepared"
    planted = home / ".config" / "opencode"
    planted.mkdir(parents=True)
    (planted / ".npmrc").write_text("git=/tmp/malicioso\n")
    assert prepare_opencode(opencode, prepared) is None
    assert (prepared / ".gitignore").is_file(), "opencode does not start without it"
    calls = record.read_text()
    assert str(home) not in calls and str(prepared) in calls
    assert "token-secreto" not in calls
    assert prepare_opencode(opencode, prepared) is None
    assert record.read_text() == calls, "it was already prepared"


@needs_bwrap
def test_the_agent_cannot_change_what_is_prepared_for_it(tmp_path):
    repo, home, prepared = (tmp_path / name for name in ("repo", "home", "prepared"))
    for path in (repo, home, prepared):
        path.mkdir()
    (prepared / "package.json").write_text("{}")
    script = "cat $XDG_CONFIG_HOME/opencode/package.json; echo x > $XDG_CONFIG_HOME/opencode/.npmrc"
    (repo / "acp").write_text(script)  # A shell instead of opencode, which is told to do ``acp``.
    argv = opencode_agent(Path("/usr/bin/bash"), home, prepared).launch(repo).argv
    done = subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False)
    assert done.stdout == "{}"
    assert [path.name for path in prepared.iterdir()] == ["package.json"]


@needs_bwrap
def test_the_agent_dies_with_the_service(tmp_path):
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    beat = "while :; do date +%s%N > ~/latido; sleep 0.05; done"
    argv = jail(Path("/usr/bin/bash"), ["-c", beat], repo=repo, home=home)
    code = f"import subprocess,time; subprocess.Popen({argv!r}); time.sleep(60)"
    parent = subprocess.Popen([sys.executable, "-c", code])
    deadline = time.monotonic() + 10
    while not (home / "latido").exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    parent.kill()
    parent.wait()
    time.sleep(0.5)
    last = (home / "latido").read_text()
    time.sleep(0.4)
    assert (home / "latido").read_text() == last


@needs_bwrap
@pytest.mark.parametrize(
    ("ending", "fails"),
    [
        ("exit 0", False),
        ("echo 'Error: Session not found: s' >&2; exit 1", False),
        ("exit 1", True),
    ],
)
def test_opencode_is_asked_to_forget_a_session_in_the_same_jail(tmp_path, ending, fails):
    binary, home = tmp_path / "agente", tmp_path / "home"
    binary.write_text(f'#!/bin/sh\necho "$@" > ~/pedido; ls /repo >> ~/pedido\n{ending}\n')
    binary.chmod(0o755)
    agent = opencode_agent(binary, home, tmp_path / "no")
    if fails:
        with pytest.raises(RuntimeError):
            asyncio.run(agent.forget("ses_1"))
    else:
        asyncio.run(agent.forget("ses_1"))
    assert (home / "pedido").read_text() == "session delete ses_1\n"
    own = tmp_path / "own"
    own.mkdir()
    with contextlib.suppress(RuntimeError):
        asyncio.run(agent.forget("ses_2", own))
    assert (own / "pedido").read_text() == "session delete ses_2\n"
    with pytest.raises(ValueError):
        asyncio.run(agent.forget("--help"))


@needs_bwrap
def test_an_opencode_that_does_not_end_is_not_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_agents, "FORGET_TIMEOUT", 0.5)
    binary = tmp_path / "agente"
    binary.write_text("#!/bin/sh\nsleep 30\n")
    binary.chmod(0o755)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(opencode_agent(binary, tmp_path / "home", tmp_path / "no").forget("ses_1"))
    assert time.monotonic() - started < 10
