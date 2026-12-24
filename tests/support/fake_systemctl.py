"""Enough of systemctl to rehearse deploy/chat.sh: units really start, with their settings.

As in systemd, a changed file counts only after daemon-reload, and a oneshot unit that is working
says `activating`, which is not active. A unit with a limit of starts that kept failing does not
start again until reset-failed.
"""

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from pathlib import Path

DISK, LOADED = Path("/etc/systemd/system"), Path("/run/loaded")
STATE, ENABLED = Path("/run/units"), Path("/run/enabled")


def settings(unit):
    files = [LOADED / unit, *sorted((LOADED / f"{unit}.d").glob("*.conf"))]
    env, command = {"PATH": "/usr/bin:/bin"}, ""
    for text in (file.read_text().replace("\\\n", " ") for file in files):
        for key, value in re.findall(r"^(\w+)=(.*)$", text, re.MULTILINE):
            if key == "ExecStart":
                command = value
            elif key == "Environment":
                env.update([value.split("=", 1)])
            elif key == "EnvironmentFile":
                lines = Path(value).read_text().splitlines()
                env.update((name, raw.strip('"')) for name, raw in (x.split("=", 1) for x in lines))
    # Like systemd, "$NAME" alone is split into words.
    words = []
    for word in shlex.split(command):
        words += env.get(word[1:], "").split() if word.startswith("$") else [word]
    return words, env


def pid_of(unit):
    file = STATE / unit
    pid = json.loads(file.read_text()) if file.exists() else 0
    try:
        zombie = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1][0] == "Z"
    except OSError:
        return 0
    return 0 if zombie else pid


def stop(unit):
    pid = pid_of(unit)
    if pid:
        os.killpg(pid, signal.SIGKILL)
    (STATE / unit).unlink(missing_ok=True)


def start(unit):
    died = (STATE / unit).exists() and not pid_of(unit)
    if died and "StartLimitBurst" in (LOADED / unit).read_text():
        sys.exit(f"{unit}: Start request repeated too quickly.")
    stop(unit)
    words, env = settings(unit)
    with open(f"/run/{unit}.log", "a") as log:
        child = subprocess.Popen(
            words, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
        )
    (STATE / unit).write_text(json.dumps(child.pid))


for folder in (STATE, ENABLED):
    folder.mkdir(exist_ok=True)
action, *rest = sys.argv[1:]
names = [name if "." in name else f"{name}.service" for name in rest if not name.startswith("-")]
services = [name for name in names if name.endswith(".service")]
if action == "daemon-reload":
    shutil.rmtree(LOADED, ignore_errors=True)
    shutil.copytree(DISK, LOADED)
elif action == "is-active":
    working = Path(f"/run/working-{names[0]}").exists()
    state = "activating" if working else "active" if pid_of(names[0]) else "inactive"
    if "-q" not in rest:
        print(state)
    sys.exit(0 if state == "active" else 3)
elif action == "reset-failed":
    for name in names:
        if not pid_of(name):
            (STATE / name).unlink(missing_ok=True)
elif action == "enable":
    for name in names:
        (ENABLED / name).touch()
elif action == "disable":
    for name in names:
        (ENABLED / name).unlink(missing_ok=True)
if action == "restart" or (action == "enable" and "--now" in rest):
    for name in services:
        if action == "restart" or not pid_of(name):
            start(name)
elif action == "stop" or (action == "disable" and "--now" in rest):
    for name in services:
        stop(name)
