"""The only way out of a jail: the web, and never this server nor its network (spec 57)."""

from __future__ import annotations

import contextlib
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

from compass_factory.adapters import chat_net
from compass_factory.adapters.chat_agents import jail

NEEDS_JAIL = pytest.mark.skipif(
    not all(map(shutil.which, ("bwrap", "/usr/bin/python3"))), reason="needs bwrap and python3"
)


@pytest.mark.parametrize(
    "address",
    [
        *("127.0.0.1", "127.9.9.9", "0.0.0.0", "10.0.0.4", "172.18.0.1", "192.168.1.1"),
        *("169.254.169.254", "100.64.0.1", "224.0.0.1", "239.1.1.1", "255.255.255.255"),
        *("fec0::1", "::127.0.0.1", "4000::1", "2001:db8::1", "ff0e::1"),
        *("::1", "::", "fe80::1%eth0", "fc00::1", "ff02::1", "::ffff:127.0.0.1"),
        *(
            "::ffff:8.8.8.8",
            "64:ff9b::7f00:1",
            "64:ff9b:1::1",
            "2002:7f00:1::",
            "2001:0:4136:e378::1",
        ),
    ],
)
def test_nothing_of_this_machine_nor_of_its_network_is_public(address):
    assert not chat_net.public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "140.82.121.4", "2606:4700::1111"])
def test_the_internet_is_public(address):
    assert chat_net.public(address)


@pytest.fixture
def server():
    """Something that listens on this machine, as kband and the chat do. It answers in capitals."""
    port = socket.create_server(("0.0.0.0", 0))
    seen = []

    def attend():
        while True:
            try:
                here, _ = port.accept()
            except OSError:
                return
            with here:
                said = b""
                while read := here.recv(1000):
                    said += read
                seen.append(said)
                here.sendall(said.upper())

    threading.Thread(target=attend, daemon=True).start()
    yield port.getsockname()[1], seen
    port.close()


def talk(sent: bytes, ends: bool = True) -> bytes:
    """What the proxy answers to whoever says that and nothing else."""
    ours, theirs = socket.socketpair()
    with ours:
        room = threading.Semaphore(0)
        threading.Thread(target=chat_net._attend, args=(theirs, room), daemon=True).start()
        ours.settimeout(10)
        ours.sendall(sent)
        if ends:
            ours.shutdown(socket.SHUT_WR)
        answer = b"".join(iter(lambda: ours.recv(1000), b""))
        assert room.acquire(timeout=10)  # It leaves its place to another.
        return answer


def test_what_goes_through_arrives_whole_in_both_directions(server, monkeypatch):
    port, _ = server
    monkeypatch.setattr(chat_net, "PORTS", (port,))
    # From one address of this machine to another, which is as near as it gets to going out.
    monkeypatch.setattr(chat_net, "public", lambda address: address == "127.0.0.2")
    head, _, body = talk(b"CONNECT 127.0.0.2:%d HTTP/1.1\r\n\r\nhola" % port).partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200 ")
    assert body == b"HOLA"


def test_a_public_address_of_this_machine_is_this_machine(server, monkeypatch):
    port, seen = server
    monkeypatch.setattr(chat_net, "PORTS", (port,))
    monkeypatch.setattr(chat_net, "public", lambda address: True)
    assert talk(b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\nhola" % port).startswith(b"HTTP/1.1 403")
    assert b"hola" not in b"".join(seen)


def test_a_thread_that_does_not_start_does_not_close_the_door(monkeypatch):
    ours, theirs = socket.socketpair()
    port = socket.create_server(("127.0.0.1", 0))
    place, real = port.getsockname(), threading.Thread
    socket.send_fds(ours, [b"x"], [port.fileno()])
    port.close()
    real(target=chat_net._open, args=(theirs,), daemon=True).start()

    def full(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(chat_net.threading, "Thread", full)
    with socket.create_connection(place, timeout=5) as here:
        assert here.recv(1) == b""
    monkeypatch.setattr(chat_net.threading, "Thread", real)
    with socket.create_connection(place, timeout=5) as here:
        here.sendall(b"GET / HTTP/1.1\r\n\r\n")
        assert here.recv(12) == b"HTTP/1.1 405"


def test_only_the_ports_of_the_web(server, monkeypatch):
    port, seen = server
    monkeypatch.setattr(chat_net, "public", lambda address: True)
    assert talk(b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % port).startswith(b"HTTP/1.1 403")
    assert not seen and chat_net.PORTS == (80, 443)


def test_everything_else_is_refused(server, monkeypatch):
    port, seen = server
    assert talk(b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % port).startswith(b"HTTP/1.1 403")
    monkeypatch.setattr(chat_net, "PORTS", (port,))
    for host in (b"127.0.0.1", b"localhost", b"[::1]", b"[::ffff:127.0.0.1]", b"0.0.0.0"):
        assert talk(b"CONNECT %s:%d HTTP/1.1\r\n\r\n" % (host, port)).startswith(b"HTTP/1.1 403")
    for name in (b"no-existe.invalid", b"a..b", b"." * 300):
        assert b" 200 " not in talk(b"CONNECT %s:%d HTTP/1.1\r\n\r\n" % (name, port))
    assert talk(b"GET http://127.0.0.1/ HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 405")
    assert talk(b"CONNECT 127.0.0.1:99999 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")
    assert talk(b"") == b""
    with contextlib.suppress(ConnectionResetError, BrokenPipeError):  # It does not hear it all.
        assert talk(b"x" * 40_000, ends=False) == b""
    assert not seen


INSIDE = r"""
port=$1
direct() { (exec 3<>/dev/tcp/$1/$2) 2>/dev/null && echo "direct $1 open" || echo "direct closed"; }
ask() {
  exec 3<>/dev/tcp/127.0.0.1/3128
  printf 'CONNECT %s HTTP/1.1\r\n\r\n' "$1" >&3
  read -r answer <&3
  echo "$answer"
}
direct 127.0.0.1 "$port"
direct 1.1.1.1 443
ask "127.0.0.1:$port"
ask "127.0.0.1:443"
ask "169.254.169.254:80"
echo "$HTTPS_PROXY $no_proxy"
ls /proc/self/fd | wc -l
exit 7
"""


@NEEDS_JAIL
def test_from_inside_of_the_jail_this_server_cannot_be_reached(tmp_path: Path, server):
    port, seen = server
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    args = ["-c", INSIDE, "x", str(port)]
    argv = jail(Path("/usr/bin/bash"), args, repo=repo, home=home)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    said = done.stdout.splitlines()
    assert said[:2] == ["direct closed", "direct closed"], done.stderr
    assert [line.split()[1] for line in said[2:5]] == ["403"] * 3
    assert said[5] == "http://127.0.0.1:3128 localhost,127.0.0.1,::1"
    # Its own end is told, and nothing was heard out here.
    assert done.returncode == 7 and not seen


@NEEDS_JAIL
def test_the_first_program_gets_nothing_of_ours_open(tmp_path: Path):
    repo, home = tmp_path / "repo", tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    argv = jail(Path("/usr/bin/bash"), ["-c", "echo /proc/self/fd/*"], repo=repo, home=home)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    numbers = {int(Path(p).name) for p in done.stdout.split() if Path(p).name.isdigit()}
    assert numbers <= {0, 1, 2, 3}, done.stdout  # The last one is that of the listing itself.
