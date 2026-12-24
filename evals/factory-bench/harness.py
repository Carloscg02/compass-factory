"""Run one frozen probe against one disposable copy of the rules. Never sees expected results."""

import json
import os
import runpy
import sqlite3
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

PROCESS = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.fork", "pty.spawn")
CHANGES = (
    "os.mkdir", "os.remove", "os.rmdir", "os.truncate", "os.chmod", "os.chown", "os.utime",
    "os.setxattr", "os.removexattr", "shutil.rmtree", "sqlite3.connect",
)
TWO_PATHS = ("os.rename", "os.link", "os.symlink")  # os.replace and shutil.move raise os.rename
WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def main() -> None:
    probe_path, source, fault = Path(sys.argv[1]), Path(sys.argv[2]).resolve(), sys.argv[3]
    checks = json.load(sys.stdin)
    out, sys.stdout = sys.stdout, sys.stderr
    sandbox = str(Path.cwd().resolve()) + os.sep
    denied: list[str] = []

    def inside(path) -> bool:
        if isinstance(path, int) or path in ("", ":memory:", os.devnull):
            return True
        path = os.fsdecode(path)
        if path.startswith("file:"):  # The queue itself opens SQLite with this kind of address.
            path = unquote(urlsplit(path).path)
            if path in ("", ":memory:"):
                return True
        return (os.path.realpath(path) + os.sep).startswith(sandbox)

    def no_attach(action, *_) -> int:
        if action != sqlite3.SQLITE_ATTACH:
            return sqlite3.SQLITE_OK
        denied.append("sqlite3 ATTACH")
        return sqlite3.SQLITE_DENY

    connect = sqlite3.connect

    def connect_without_attach(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_authorizer(no_attach)
        return connection

    def guard(event, args) -> None:
        blocked = event in PROCESS or event.startswith("socket.") and event != "socket.gethostname"
        blocked |= event == "import" and args[0].startswith("multiprocessing.popen_")
        blocked |= event in CHANGES and not inside(args[0])
        blocked |= event in TWO_PATHS and not (inside(args[0]) and inside(args[1]))
        blocked |= event == "open" and bool(args[2] & WRITE) and not inside(args[0])
        if blocked:
            denied.append(event)
            raise PermissionError(f"bench denies {event}")

    sys.path.insert(0, str(source))
    probe = runpy.run_path(str(probe_path))
    if fault == "fault":
        probe["break_rule"](source)
    # Attaching a database raises no audit event.
    sqlite3.connect = sqlite3.dbapi2.connect = connect_without_attach
    sys.addaudithook(guard)

    results = {}
    for check in checks:
        denied.clear()
        try:
            observed = probe["observe"](check["input"])
            if not isinstance(observed, str):
                raise TypeError("probe must return text")
            result = {"observed": observed}
        except ImportError as exc:
            # The rule did not exist in this version. Any other missing import is a tool error.
            known = (exc.name or "").startswith("compass_factory")
            result = {"absent": True} if known else {"error": type(exc).__name__}
        except Exception as exc:
            result = {"error": type(exc).__name__, "detail": str(exc)[:300]}
        # Rules may swallow the exception, so a denied action always invalidates the check.
        results[check["id"]] = {"error": f"denied {denied[0]}"} if denied else result

    package = sys.modules.get("compass_factory")
    if package is None or not Path(package.__file__).resolve().is_relative_to(source):
        raise SystemExit("rules were not loaded from the version under test")
    json.dump(results, out)


if __name__ == "__main__":
    main()
