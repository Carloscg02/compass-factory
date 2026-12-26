"""The way out of an agent: only to the web, and never to this server nor to its private network.

    python chat_net.py <bwrap and its options> -- <program> <its arguments>

The jail has no network of its own, so a command of the agent cannot reach what listens on this
machine. The only door is a proxy (CONNECT) that runs out here, in this process. Inside, the first
thing that starts opens the port of that proxy, hands it out through a socket, and becomes the
agent: nothing of ours stays in there. Only with the standard library.
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import re
import select
import signal
import socket
import subprocess
import sys
import threading

PORT = 3128
PORTS = (80, 443)
_CONNECT = re.compile(
    rb"CONNECT (?:\[([0-9a-fA-F:.]+)\]|([A-Za-z0-9._-]+)):(\d{1,5}) HTTP/1\.[01]\r\n"
)
_MAX_HEAD = 16 * 1024
_CONNECT_TIMEOUT = 20
_HEAD_TIMEOUT = 30
_MAX_OPEN = 128
_IN_USE = ipaddress.ip_network("2000::/3")

# It runs inside, with the Python of the system: from 3.9 on.
INSIDE = f"""
import os, socket, sys
door = socket.socket(fileno=int(sys.argv[1]))
port = socket.socket()
port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
port.bind(("127.0.0.1", {PORT}))
port.listen(64)
socket.send_fds(door, [b"x"], [port.fileno()])
door.close()
port.close()
os.execv(sys.argv[2], sys.argv[2:])
"""


def proxy_env() -> dict[str, str]:
    """What tells the programs where the door is."""
    url, here = f"http://127.0.0.1:{PORT}", "localhost,127.0.0.1,::1"
    env = {"HTTPS_PROXY": url, "HTTP_PROXY": url, "ALL_PROXY": url, "NO_PROXY": here}
    return env | {name.lower(): value for name, value in env.items()} | {"NODE_USE_ENV_PROXY": "1"}


def public(address: str) -> bool:
    """Whether it is somewhere in the Internet, written in any way."""
    found = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(found, ipaddress.IPv6Address):
        # Another address in disguise, or nothing that is in use. Nobody serves the web like that.
        if found.sixtofour or found.teredo or found not in _IN_USE:
            return False
    return found.is_global and not found.is_multicast


def _reach(host: str, port: int) -> socket.socket | None:
    """A connection to the first address that is allowed. The name is not looked up twice."""
    for family, kind, _, _, place in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        if not public(str(place[0])):
            continue
        there = socket.socket(family, kind)
        there.settimeout(_CONNECT_TIMEOUT)
        try:
            there.connect(place)
        except OSError:
            there.close()
            continue
        if there.getsockname()[0] == there.getpeername()[0]:
            there.close()  # A public address, but of this same machine.
            continue
        there.settimeout(None)
        return there
    return None


def _refuse(here: socket.socket, status: str, why: str) -> None:
    body = f"kband: {why}\n".encode()
    head = f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    here.sendall(head.encode() + body)


def _serve(here: socket.socket) -> None:
    head = b""
    here.settimeout(_HEAD_TIMEOUT)
    while b"\r\n\r\n" not in head:
        read = here.recv(4096)
        if not read or len(head) > _MAX_HEAD:
            return
        head += read
    here.settimeout(None)
    asked, _, early = head.partition(b"\r\n\r\n")
    found = _CONNECT.match(asked + b"\r\n")
    if not found:
        return _refuse(here, "405 Method Not Allowed", "only https")
    host, port = (found[1] or found[2]).decode(), int(found[3])
    if port not in PORTS:
        return _refuse(here, "403 Forbidden", "only the ports of the web")
    try:
        there = _reach(host, port)
    except (OSError, UnicodeError):
        return _refuse(here, "502 Bad Gateway", "unknown place")
    if there is None:
        return _refuse(here, "403 Forbidden", "this place is not allowed or does not answer")
    with there:
        here.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        there.sendall(early)
        _join(here, there)


def _join(one: socket.socket, other: socket.socket) -> None:
    towards = {one: other, other: one}
    while towards:
        for ready in select.select(list(towards), [], [])[0]:
            data = ready.recv(65536)
            if data:
                towards[ready].sendall(data)
            else:  # It said all it had to say; the other one may go on.
                towards.pop(ready).shutdown(socket.SHUT_WR)


def _attend(here: socket.socket, room: threading.Semaphore) -> None:
    try:
        with here:
            _serve(here)
    except (OSError, ValueError):
        pass  # One of the two is gone.
    finally:
        room.release()


def _open(door: socket.socket) -> None:
    """Attend the port that the inside hands out, until this process ends."""
    _, given, _, _ = socket.recv_fds(door, 1, 1)
    door.close()
    if not given:
        return
    port, room = socket.socket(fileno=given[0]), threading.Semaphore(_MAX_OPEN)
    while True:
        room.acquire()
        here, _ = port.accept()
        try:
            threading.Thread(target=_attend, args=(here, room), daemon=True).start()
        except RuntimeError:  # There is no room for one more: the next one may have it.
            here.close()
            room.release()


def _end_together() -> None:
    """Whoever started this may be killed without a word, and then nobody would end the jail."""
    parent = os.getppid()
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
    if os.getppid() != parent:
        os._exit(143)  # It has just gone.


def main(args: list[str]) -> int:
    _end_together()
    split = args.index("--")
    ours, theirs = socket.socketpair()
    start = ["/usr/bin/python3", "-I", "-c", INSIDE, str(theirs.fileno())]
    argv = [*args[:split], *start, *args[split + 1 :]]
    process = subprocess.Popen(argv, pass_fds=[theirs.fileno()])
    theirs.close()
    threading.Thread(target=_open, args=(ours,), daemon=True).start()
    # Told to end, it goes at once and the jail with it (--die-with-parent).
    signal.signal(signal.SIGTERM, lambda *_: os._exit(143))
    code = process.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.stdout.flush()
    os._exit(main(sys.argv[1:]))
