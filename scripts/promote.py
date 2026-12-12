"""Static host controller. Run the release helper as factory, never load code from a checkout."""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

STATE = Path("/var/lib/kband-delivery")
HOME = Path("/home/factory")
HELPER = Path("/opt/kband-delivery/release.py")
PYTHON = HOME / ".venv/bin/python"
WORKER = "compass-worker"
SERVICES = ("compass-serve", "compass-telegram")
URL = os.environ.get("KBAND_BASE_URL", "").rstrip("/")
REVISION = re.compile(r"(?:[a-f0-9]{40}|legacy)")


def call(*args):
    return subprocess.check_output(args, text=True).strip()


def helper(action, *args):
    cmd = (str(PYTHON), "-I", str(HELPER), action, *args)
    if action == "poll":
        return call(
            "systemd-run",
            "--quiet",
            "--collect",
            "--wait",
            "--pipe",
            "--uid=factory",
            f"--working-directory={HOME}",
            f"--property=EnvironmentFile={HOME}/.env",
            "--property=UMask=0077",
            "--property=RuntimeMaxSec=900",
            *cmd,
        )
    return call("sudo", "-n", "-Hu", "factory", *cmd)


def services(action, *names):
    # With multiple units is-active succeeds when just one unit is active.
    if action == "is-active":
        for name in names:
            call("systemctl", action, name)
        return
    call("systemctl", action, *names)


def verify(sha):
    for attempt in range(12):
        try:
            services("is-active", *SERVICES)
            helper("check", sha, URL)
            return
        except subprocess.CalledProcessError:
            if attempt == 11:
                raise
            time.sleep(2)


def remember(name, value):
    tmp = STATE / (name + ".tmp")
    tmp.write_text(value)
    tmp.replace(STATE / name)


def restore(previous, candidate):
    remember("blocked", candidate)
    services("stop", WORKER)
    try:
        helper("switch", previous)
        services("restart", *SERVICES)
        verify(previous)
    finally:
        services("start", WORKER)
    services("is-active", WORKER, *SERVICES)
    (STATE / "pending").unlink(missing_ok=True)
    print(f"Restored {previous}. Blocked {candidate}.", flush=True)


def promote(previous, candidate):
    for sha in (previous, candidate):
        if not REVISION.fullmatch(sha):
            raise ValueError("Invalid release ID")
    if previous == candidate or candidate == "legacy":
        return
    if (STATE / "blocked").exists() and (STATE / "blocked").read_text() == candidate:
        print(f"Revision {candidate} blocked after rollback.")
        return
    if helper("ready", candidate) != "ready":
        print("Busy or newer commit available. Deferring.")
        return
    remember("pending", json.dumps([previous, candidate]))
    try:
        # Worker receives SIGTERM only in the main process. It finishes a raced claim.
        services("stop", WORKER)
        if helper("ready", candidate) != "ready":
            services("start", WORKER)
            (STATE / "pending").unlink()
            return
        helper("backup", candidate)
        helper("switch", candidate)
        services("restart", *SERVICES)
        verify(candidate)
        print(helper("sync", candidate), flush=True)
        services("start", WORKER)
        time.sleep(3)
        services("is-active", WORKER, *SERVICES)
        helper("check", candidate, URL)
        remember("previous", previous)
        (STATE / "pending").unlink()
        print(f"Validated and activated {candidate}", flush=True)
    except BaseException:
        restore(previous, candidate)
        raise


def main():
    if not URL:
        raise ValueError("KBAND_BASE_URL must point to the local web service")
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = STATE / "pending"
        if pending.is_file():
            restore(*json.loads(pending.read_text()))
            return
        previous = Path(os.readlink(HOME / "kband/current")).name
        if sys.argv[1:] == ["rollback"]:
            restore((STATE / "previous").read_text(), previous)
        elif sys.argv[1:]:
            raise ValueError("Expected rollback or no arguments")
        else:
            candidate = helper("poll")
            if candidate:
                promote(previous, candidate)


if __name__ == "__main__":
    main()
