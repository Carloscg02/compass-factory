"""Renew the GitHub token of a kband server: ask for it hidden, try it there, only then save it.

    python3 scripts/renew_github_token.py ubuntu@server -i ~/.ssh/key

This same file runs on the server through ssh. The token travels by standard input, never in a
command line. It does not restart anything nor touch the delivery timer.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

HOME = Path("/home/factory")
PROJECT = "Carloscg02/compass-factory"
TOKEN = re.compile(r"github_pat_[A-Za-z0-9_]{20,}")
UNCHANGED = "No se ha cambiado nada."


def replace_token(path: Path, token: str) -> None:
    """Change only the line of GH_TOKEN, at once, keeping the owner and closed permissions."""
    text, found = re.subn(r"(?m)^GH_TOKEN=.*$", lambda _: f"GH_TOKEN={token}", path.read_text())
    if found != 1:
        raise ValueError(f"Se esperaba una línea GH_TOKEN y hay {found}.")
    owner = path.stat()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.")
    try:
        os.fchmod(fd, 0o600)
        os.fchown(fd, owner.st_uid, owner.st_gid)
        with os.fdopen(fd, "w") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def try_token(run, home: Path):
    """Yield (what, works, detail) for each thing kband does with the token. Creates nothing."""
    user = run("gh", "api", "-i", "user")
    yield "GitHub reconoce el token", user.returncode == 0, user.stderr
    if user.returncode:
        return
    for line in user.stdout.splitlines():
        if line.lower().startswith("github-authentication-token-expiration:"):
            yield "caduca el " + line.split(":", 1)[1].strip(), True, ""

    sha = Path(os.readlink(home / "kband/current")).name
    query = f"branch=master&event=push&head_sha={sha}"
    found = run("gh", "api", f"repos/{PROJECT}/actions/workflows/deploy.yml/runs?{query}")
    runs = json.loads(found.stdout)["workflow_runs"] if found.returncode == 0 else []
    yield "encuentra la compilación actual", bool(runs), found.stderr or "sin ejecuciones"
    if runs:
        with tempfile.TemporaryDirectory(prefix="kband-token-") as tmp:
            os.chmod(tmp, 0o777)  # Another user writes there. Nothing private: a public build.
            name = f"kband-ui-{sha}"
            got = run(
                *("gh", "run", "download", str(int(runs[0]["id"]))),
                *("-R", PROJECT, "-n", name, "-D", tmp),
            )
            yield "descarga el paquete de la entrega", got.returncode == 0, got.stderr

    for clone in sorted((home / "repos").iterdir()):
        origin = run("git", "remote", "get-url", "origin", cwd=clone)
        url = origin.stdout.strip()
        repo = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+?)(\.git)?/?", url)
        if not repo:
            continue
        ref = "HEAD:refs/heads/kband-comprobar-permiso"
        push = run("git", "push", "--dry-run", "origin", ref, cwd=clone)
        yield f"{clone.name}: puede subir ramas", push.returncode == 0, push.stderr
        # From a branch that does not exist: 422 with permission, 403 or 404 without it.
        pull = run(
            *("gh", "api", "-X", "POST", f"repos/{repo[1]}/pulls", "-f", "title=permiso"),
            *("-f", "head=kband-rama-que-no-existe", "-f", "base=master"),
        )
        yield f"{clone.name}: puede abrir PR", "HTTP 422" in pull.stderr, pull.stderr


def on_server() -> None:
    import pwd

    token = sys.stdin.readline().strip()
    user = pwd.getpwnam("factory")
    env = {
        "HOME": str(HOME),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        "GH_PROMPT_DISABLED": "1",
        "GH_TOKEN": token,
    }

    def run(*cmd, cwd=HOME):
        who = {"user": user.pw_uid, "group": user.pw_gid, "extra_groups": []}
        return subprocess.run(
            cmd, cwd=cwd, env=env, text=True, capture_output=True, timeout=120, **who
        )

    works = True
    for what, good, detail in try_token(run, HOME):
        works = works and good
        why = "" if good else ": " + " ".join(detail.replace(token, "[token]").split())[-200:]
        print(f"  {'bien ' if good else 'FALLA'}  {what}{why}", flush=True)
    if not works:
        sys.exit(UNCHANGED)
    replace_token(HOME / ".env", token)
    print("Guardado. La entrega lo usa ya; worker, web y Telegram, desde su próximo reinicio.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Renueva el token de GitHub de un servidor kband.")
    parser.add_argument("host", help="usuario@servidor, con sudo")
    parser.add_argument("-i", dest="key", help="clave SSH")
    args = parser.parse_args()
    token = getpass.getpass("Pega el token nuevo (no se verá) y pulsa Intro: ").strip()
    if not TOKEN.fullmatch(token):
        sys.exit(f"No parece un token fine-grained (github_pat_...). {UNCHANGED}")
    code = base64.b64encode(Path(__file__).read_bytes()).decode()
    load = f"import base64;exec(base64.b64decode('{code}'))"
    ssh = ["ssh", "-o", "ConnectTimeout=15", *(["-i", args.key] if args.key else []), args.host]
    remote = f"sudo -n python3 -I -c {shlex.quote(load)} --on-server"
    sys.exit(subprocess.run([*ssh, remote], input=token + "\n", text=True).returncode)


if __name__ == "__main__":
    on_server() if sys.argv[1:] == ["--on-server"] else main()
