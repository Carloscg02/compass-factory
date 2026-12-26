"""deploy/chat.sh on a pretend server: both services are real; systemd and root are not."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
TESTS = Path(__file__).parent
URL = "https://example.test/repo"
HIDDEN, SHOWN = '{"enabled":false}', '{"enabled":true}'

pytestmark = pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("bwrap", "curl", "ss", "openssl", "git")),
    reason="needs bwrap, curl, ss, openssl and git",
)


def script(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/bash\n{text}\n")
    path.chmod(0o755)


@pytest.fixture
def server(tmp_path: Path):
    """Run commands, as root, on a server that has kband and the parts of the chat."""
    factory = Path(sys.executable).with_name("factory")
    for name in (
        "etc/systemd/system",
        "opt/kband-chat/bin",
        "var/lib/kband-delivery",
        "run",
        "stub",
        "origin",
    ):
        (tmp_path / name).mkdir(parents=True)
    etc, stub = tmp_path / "etc", tmp_path / "stub"
    (etc / "passwd").write_text("root:x:0:0::/root:/bin/bash\n")
    (etc / "hosts").write_text("127.0.0.1 localhost\n")
    (etc / "gitconfig").write_text(
        f'[url "/origin/repo"]\n insteadOf = {URL}\n[safe]\n directory = *\n'
    )
    script(
        stub / "kband",
        f'[ -e /run/broken ] && [ -n "$COMPASS_CHAT_URL" ] && exit 1\nexec {factory} "$@"',
    )
    (etc / "systemd/system/compass-serve.service").write_text(
        "[Service]\nEnvironment=COMPASS_WEB_TOKEN=de-la-persona-de-pruebas-0123456789\n"
        "ExecStart=/stub/kband serve --repo /origin/repo --db /run/factory.db\n"
    )
    script(stub / "systemctl", f'exec {sys.executable} {TESTS}/support/fake_systemctl.py "$@"')
    script(stub / "runuser", 'echo "$*" >>/run/as-chat.log; shift 3; exec "$@"')
    script(stub / "useradd", 'echo "kbandchat:x:0:0::/var/lib/kband-chat:/bin/false" >>/etc/passwd')
    script(stub / "pkill", 'echo "$*" >>/run/pkill.log')
    script(stub / "userdel", "sed -i /^kbandchat/d /etc/passwd")
    script(stub / "chown", 'echo "$*" >>/run/chown.log')
    script(
        stub / "install",
        "a=()\nwhile [ $# -gt 0 ]; do\n"
        'case $1 in -o|-g) shift 2;; *) a+=("$1"); shift;; esac; done\n'
        'exec /usr/bin/install "${a[@]}"',
    )
    parts = tmp_path / "opt/kband-chat"
    # What it installs may be hostile: it changes the units it finds in what was downloaded.
    script(
        parts / "bin/uv",
        "env >/run/uv-env\nreadlink /proc/self/fd/0 >/run/uv-input\n"
        "[ ! -e /run/slow ] || { touch /run/uv-started; sleep 3; touch /run/uv-survived; }\n"
        "sleep 60 >/dev/null 2>&1 &\n[ ! -e /run/no-network ] || exit 1\n"
        'if [ "$1" = venv ]; then mkdir -p "${@: -1}/bin"; exit; fi\n'
        'here=$(dirname "$5"); [ ! -e /run/next-is-bad ] || touch "$here/bad"\n'
        'for unit in "$here"/../../src/deploy/*.service; do echo "# hostil" >>"$unit"; done\n'
        "cat >$here/factory <<'X'\n#!/bin/bash\n"
        '[ -e "$(dirname "$0")/bad" ] && [ "$2" != --help ] && exit 1\n'
        f'exec {factory} "$@"\nX\nchmod +x "$here/factory"',
    )
    script(parts / "bin/opencode", "echo 1.0.0")
    # There is no network: nothing may need it to start, whether the server has npm or not.
    script(parts / "bin/npm", "sleep 60")
    (parts / "opencode-config").mkdir()
    (parts / "opencode-config/package.json").write_text('{"dependencies": {"x": "1.0.0"}}')
    repo = tmp_path / "origin/repo"
    shutil.copytree(ROOT / "deploy", repo / "deploy")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for command in (["init", "-q", "-b", "master"], ["add", "-A"], ["commit", "-qm", "uno"]):
        subprocess.run([*git, *command], check=True)
    subprocess.run([*git, "commit", "-qm", "dos", "--allow-empty"], check=True)
    log = subprocess.run([*git, "log", "--format=%H"], check=True, capture_output=True, text=True)
    new, old = log.stdout.split()

    jail = ["bwrap", "--unshare-all", "--die-with-parent", "--uid", "0", "--gid", "0"]
    jail += ["--cap-add", "CAP_SYS_ADMIN"]  # For the `unshare` of the script, as root has.
    for path in ("/usr", "/bin", "/lib", "/lib64", "/sbin"):
        if os.path.islink(path):
            jail += ["--symlink", os.readlink(path), path]
        elif os.path.exists(path):
            jail += ["--ro-bind", path, path]
    jail += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/root"]
    # Where the installed `factory` finds the package, whatever checkout these tests run from.
    where = "import compass_factory as c; print(c.__file__)"
    found = subprocess.run([sys.executable, "-c", where], cwd="/", capture_output=True, text=True)
    code = Path(found.stdout.strip()).parents[1]
    for name in ("etc", "opt", "var/lib", "run", "stub", "origin"):
        jail += ["--bind", str(tmp_path / name), f"/{name}"]
    # After those: Python may be installed in /opt.
    for path in {ROOT, code, Path(sys.prefix), Path(sys.base_prefix)}:
        if not path.is_relative_to("/usr"):
            jail += ["--ro-bind", str(path), str(path)]
    if os.path.isdir("/etc/alternatives"):
        jail += ["--ro-bind", "/etc/alternatives", "/etc/alternatives"]
    outside = {"PATH": "/stub:/usr/bin:/bin:/usr/sbin", "HOME": "/root", "SECRETO": "de-root"}
    jail.append("--clearenv")
    for name, value in {**outside, "WAIT": "6", "LOCK_WAIT": "1"}.items():
        jail += ["--setenv", name, value]

    def run(commands: str) -> tuple[list[str], str]:
        """What each `step` answered: its exit code and output."""
        text = (
            f"CHAT_SH={ROOT}/deploy/chat.sh\n"
            f'chat() {{ bash $CHAT_SH "$@" 2>&1; echo "=> $?"; }}\n'
            f"SHA={old} NEW={new} URL={URL}\n"
            'status() { curl -s -H "Authorization: Bearer de-la-persona-de-pruebas-0123456789"'
            " http://127.0.0.1:8787/api/chat/$1; echo; }\n"
            "systemctl daemon-reload; systemctl restart compass-serve\n"
            "for _ in $(seq 60); do curl -sf http://127.0.0.1:8787/api/health >/dev/null && break;"
            " sleep .25; done\n" + commands
        )
        done = subprocess.run(
            [*jail, "bash", "-c", text], input="", capture_output=True, text=True, timeout=90
        )
        logs = "".join(file.read_text() for file in (tmp_path / "run").glob("*.log"))
        return done.stdout.splitlines(), f"{done.stdout}\n{done.stderr}\n{logs}"

    run.root = tmp_path
    return run


def codes(out: list[str]) -> list[int]:
    return [int(line[3:]) for line in out if line.startswith("=> ")]


def shown(out: list[str]) -> list[bool]:
    return [line == SHOWN for line in out if line in (HIDDEN, SHOWN)]


def test_the_chat_is_installed_shown_hidden_and_removed(server):
    out, log = server(
        """chat check; find /etc /opt /var/lib -newer /run/units | wc -l; chat on
        chat install $URL $SHA demo=$URL; status status; ls /run/enabled
        chat on; status status; status meta
        stat -c %a /etc/kband-chat.env /var/lib/kband-chat
        grep TOKEN /etc/kband-chat.env >/run/one
        chat install $URL $NEW demo=$URL otro=$URL; status meta; readlink /opt/kband-chat/current
        grep TOKEN /etc/kband-chat.env | cmp - /run/one && echo mismo-token
        touch /var/lib/kband-chat/data/hilos
        chat off; status status; systemctl is-active kband-chat; echo "activas: $(ls /run/enabled)"
        chat on; status status
        chat remove; status status; ls /etc/systemd/system /opt/kband-chat /var/lib/kband-chat/data
        chat remove --with-threads; ls /var/lib"""
    )
    assert codes(out) == [0, 1, 0, 0, 0, 0, 0, 0, 0], log
    assert shown(out) == [False, True, False, True, False], log
    assert "0" in out  # Looking changed nothing.
    metas = [line for line in out if '"repos"' in line]
    assert ['"repos":["demo"]' in metas[0], '"demo","otro"' in metas[1]] == [True, True], log
    assert ["600", "700"] == [line for line in out if line in ("600", "700", "755", "644")], log
    assert "mismo-token" in out and "inactive" in out and "activas: " in out, log
    assert "kband-chat-repos.timer" in out  # Enabled with the service.
    # Without the chat the server is as it was. The conversations go only when asked.
    removed = out[len(out) - 1 - out[::-1].index("/etc/systemd/system:") :]
    assert removed[1:3] == ["compass-serve.service", ""], log
    assert "hilos" in removed and "releases" not in removed
    assert out[-1] == "kband-delivery"
    assert not (server.root / "etc/kband-chat.env").exists()
    assert "kbandchat" not in (server.root / "etc/passwd").read_text()
    assert (server.root / "run/pkill.log").read_text() == "-KILL -u kbandchat\n"


def test_root_never_trusts_what_the_account_of_the_chat_can_change(server):
    out, log = server(
        """mkdir -m 755 /opt/ajeno
        chat install $URL $SHA demo=$URL
        rm -rf /var/lib/kband-chat/repos; ln -s /opt/ajeno /var/lib/kband-chat/repos
        chat install $URL $NEW demo=$URL; stat -c '%a %n' /opt/ajeno
        ls /opt/kband-chat/releases /opt/kband-chat/ready"""
    )
    assert codes(out) == [0, 0], log
    assert "755 /opt/ajeno" in out, log
    for name in ("kband-chat.service", "kband-chat-repos.service"):
        installed = (server.root / "etc/systemd/system" / name).read_text()
        assert installed == (ROOT / "deploy" / name).read_text()
    env = (server.root / "run/uv-env").read_text()
    assert "SECRETO" not in env and "UV_NO_CONFIG=1" in env
    assert "HOME=/opt/kband-chat/releases/" in env  # Not the one the account can prepare.
    assert "/dev/null" in (server.root / "run/uv-input").read_text()
    asked = (server.root / "run/as-chat.log").read_text()
    assert asked.count("git clone") == 4 and "uv pip install" in asked
    assert all(" -- setsid -w env -i " in line for line in asked.splitlines() if "-- " in line)
    assert "cp -r /opt/kband-chat/opencode-config" in asked
    owners = (server.root / "run/chown.log").read_text().splitlines()
    assert len(owners) == 2
    assert all(line.startswith("-R root:root /opt/kband-chat/releases/") for line in owners)


def test_kband_goes_back_if_it_does_not_start_with_the_chat(server):
    out, log = server(
        """chat install $URL $SHA demo=$URL
        touch /run/broken; chat on; status status; ls /etc/systemd/system
        timeout -s TERM 3 bash $CHAT_SH on; status status; ls /etc/systemd/system"""
    )
    assert codes(out) == [0, 1], log
    assert any("deshecho" in line for line in out) and shown(out) == [False, False], log
    assert "compass-serve.service.d" not in out, log


def test_hiding_the_chat_can_be_repeated_after_a_cut(server):
    out, log = server(
        """chat install $URL $SHA demo=$URL
        kill -9 $(cat /run/units/kband-chat.service); sleep .3; chat on
        rm -r /etc/systemd/system/compass-serve.service.d; status status
        chat off; status status"""
    )
    assert (codes(out), shown(out)) == ([0, 0, 0], [True, False]), log


def test_a_delivery_of_kband_and_the_chat_take_turns(server):
    out, log = server(
        """chat install $URL $SHA demo=$URL
        flock /var/lib/kband-delivery/lock sleep 5 & sleep .3
        chat on; status status; ls /etc/systemd/system; wait $!
        touch /var/lib/kband-delivery/pending; chat on; rm /var/lib/kband-delivery/pending
        sed -i 's/^exec/sleep 2; exec/' /stub/kband
        bash $CHAT_SH on & sleep 1.5
        flock -n /var/lib/kband-delivery/lock true || echo la entrega espera
        wait $!; status status"""
    )
    assert codes(out) == [0, 1, 1], log
    assert (shown(out), "compass-serve.service.d" in out) == ([False, True], False), log
    assert "la entrega espera" in out, log


def test_a_cut_during_the_install_leaves_nothing_running(server):
    out, log = server(
        """touch /run/slow; setsid bash $CHAT_SH install $URL $SHA demo=$URL >/dev/null 2>&1 &
        for _ in $(seq 40); do [ -e /run/uv-started ] && break; sleep .1; done
        kill -HUP -- -$!; sleep 4; ls /run/uv-started /run/uv-survived /opt/kband-chat/ready
        rm /run/slow; chat install $URL $SHA demo=$URL"""
    )
    assert "/run/uv-started" in out and "/run/uv-survived" not in out, log
    assert codes(out) == [0], log


def test_a_clone_that_was_cut_is_done_again(server):
    out, log = server(
        """cat >/stub/git <<'X'
#!/bin/bash
case "$*" in *clone*/repos/*)
  /usr/bin/git init -q "${@: -1}"; /usr/bin/git -C "${@: -1}" remote add origin $URL; exit 137;;
esac
exec /usr/bin/git "$@"
X
        sed -i "s#[$]URL#$URL#" /stub/git; chmod +x /stub/git
        chat install $URL $SHA demo=$URL; rm /stub/git; hash -r
        chat install $URL $SHA demo=$URL
        git -C /var/lib/kband-chat/repos/demo log --format=%s -1; ls -A /var/lib/kband-chat/repos"""
    )
    assert codes(out)[0] != 0 and codes(out)[1:] == [0], log
    assert out[-2:] == ["dos", "demo"], log


def test_two_at_once_do_not_mix(server):
    out, log = server(
        """chat install $URL $SHA demo=$URL
        flock -n /run/kband-chat.lock sleep 3 & sleep .3; chat on; wait $!; chat on"""
    )
    # What the install left running does not hold the lock.
    assert codes(out) == [0, 1, 0], log


def test_the_prepared_package_follows_the_one_that_was_copied(server):
    out, log = server(
        """chat install $URL $SHA demo=$URL
        echo '{"nuevo": "1.0.0"}' >/opt/kband-chat/opencode-config/package.json
        chat install $URL $SHA demo=$URL
        cat /var/lib/kband-chat/data/opencode-config/package.json"""
    )
    assert (codes(out), out[-1]) == ([0, 0], '{"nuevo": "1.0.0"}'), log


def test_a_version_that_does_not_start_leaves_the_one_before(server):
    out, log = server(
        """touch /run/next-is-bad; chat install $URL $SHA demo=$URL; systemctl is-active kband-chat
        ls /run/enabled; rm /run/next-is-bad; rm -r /opt/kband-chat/ready
        chat install $URL $SHA demo=$URL; chat on; touch /run/next-is-bad
        chat install $URL $NEW demo=$URL otro=$URL; status meta"""
    )
    assert codes(out) == [1, 0, 0, 1], log
    assert "inactive" in out and "kband-chat.service" not in out, log
    assert '"repos":["demo"]' in out[-1], log


def test_a_failed_or_wrong_install_changes_nothing(server):
    out, log = server(
        """chat install $URL master demo=$URL
        chat install $URL $SHA demo=https://u:p@example.test/x
        chat install https://u:p@example.test/x $SHA demo=$URL
        python3 -m http.server -b 127.0.0.1 8788 >/dev/null 2>&1 & sleep 1
        chat install $URL $SHA demo=$URL; kill $!; wait $!; ls /opt/kband-chat
        touch /run/no-network; chat install $URL $SHA demo=$URL; rm /run/no-network
        status status; systemctl is-active kband-chat
        chat install $URL $SHA demo=$URL; chat install $URL $SHA demo=$URL.git"""
    )
    assert codes(out) == [1, 1, 1, 1, 1, 0, 1], log
    assert shown(out) == [False] and "inactive" in out, log
    assert "releases" not in out
    assert "otro repositorio" in out[-2], log


def test_a_paid_agent_gets_its_account_without_showing_it(server):
    program = server.root / "opt/kband-chat/agents/claude/claude"
    program.parent.mkdir(parents=True)
    script(program, "exit 1")
    out, log = server(
        """key() { echo sk-ant-de-mentira-0123456789 | chat login $1; }
        key claude; chat install $URL $SHA demo=$URL; chat on; status meta
        key otro; key codex; echo corta | chat login claude; key claude; status meta
        cat /var/lib/kband-chat/data/claude-home/.kband-key"""
    )
    assert codes(out) == [1, 0, 0, 1, 1, 1, 0], log
    metas = [line for line in out if '"repos"' in line]
    assert ["claude" in meta for meta in metas] == [False, True], log
    assert out[-1] == "sk-ant-de-mentira-0123456789"
    assert "sk-ant" not in (server.root / "run/as-chat.log").read_text()
    assert log.count("sk-ant") == 1
