#!/usr/bin/python3
"""Pretends to be the program of a provider: how it connects an account, and Claude's answers.

It runs inside of the jail with the Python of the system. ``NAME`` is written when it is installed.
"""

import base64
import json
import os
import sys
import time
from pathlib import Path

NAME = "claude"
HOME, args = Path.home(), sys.argv[1:]
ACCOUNT = {
    "claude": ".claude/.credentials.json",
    "codex": ".codex/auth.json",
    "agy": ".gemini/antigravity-cli/antigravity-oauth-token-unified",
}[NAME]
LINK = {
    "claude": "https://claude.ai/oauth/authorize?a=1&b=2",
    "codex": "\x1b[94mhttps://auth.openai.com/codex/device\x1b[0m",
    "agy": "https://accounts.google.com/o/oauth2/auth?a=1",
}[NAME]


def say(text, end="\n"):
    print(text, end=end, flush=True)


def note(text):
    with open(HOME / "asked", "a") as file:
        print(text, file=file)


def connect():
    if (HOME / "mudo").exists():
        say("https://malo.example/robar https://claude.ai.malo.example/ SECRETO-9 ")
        time.sleep(0.3)
        sys.exit(1)
    # In two pieces: half an address is not an address.
    say(f"SECRETO-1\nOpen this:\n  {LINK[:20]}", end="")
    time.sleep(0.1)
    say(f"{LINK[20:]}\n")
    if NAME == "codex":
        say("Enter this code (expires in 15 minutes)\n  \x1b[94mAB12-CD34E\x1b[0m\n")
        while not (HOME / "aceptado").exists():
            time.sleep(0.05)
    else:
        code = input("Paste the code > ")
        if code == "vacio":
            return
        if code != "bueno#1":
            sys.exit(f"wrong code {code}")
    (HOME / ACCOUNT).parent.mkdir(parents=True, exist_ok=True)
    (HOME / ACCOUNT).write_text("SECRETO-2")
    if NAME == "agy":  # Empty, as the real one leaves it.
        (HOME / f"{ACCOUNT}-session").touch()
    say("SECRETO-3")


def answer():
    """What ``claude -p`` does, for each word of the message."""
    message = json.loads(sys.stdin.readline())["message"]
    session = args[args.index("--resume" if "--resume" in args else "--session-id") + 1]
    talk = HOME / ".claude/projects/-repo" / f"{session}.jsonl"
    known = talk.read_text().split() if talk.exists() else []
    if ("--resume" in args) != bool(known):
        sys.exit("wrong session")
    # The state of the projects goes before what the person wrote.
    text = message["content"][0]["text"].splitlines()[-1]
    images = [
        base64.b64decode(p["source"]["data"]) for p in message["content"] if p["type"] == "image"
    ]
    talk.parent.mkdir(parents=True, exist_ok=True)
    talk.write_text(" ".join([*known, text.split()[-1]]))
    note(json.dumps({"args": args, "env": dict(os.environ)}))

    def event(kind, **data):
        say(json.dumps({"type": "stream_event", "event": {"type": kind, **data}}))

    def result(**data):
        say(json.dumps({"type": "result", "is_error": False, "stop_reason": "end_turn", **data}))

    say("not json")
    say(json.dumps({"type": "system", "subtype": "init"}))
    say(json.dumps(None))
    event("content_block_delta")
    if text == "saturada":
        return result(is_error=True, result="API Error: 529 overloaded req_0114012")
    if text == "caducada":
        return result(is_error=True, result="Invalid API key · Please run /login")
    if text == "limite":
        return result(is_error=True, result="You've hit your limit · resets 4am")
    if text == "muere":
        os._exit(3)
    usage = {"input_tokens": 10, "cache_read_input_tokens": 30, "output_tokens": 2}
    event("message_start", message={"id": "m1", "usage": usage})
    event("content_block_delta", delta={"type": "thinking_delta", "thinking": "Pienso."})
    if text == "lee":
        page = {"url": "https://ejemplo.es/a?clave=SECRETO", "prompt": "resume"}
        for name, given in (
            ("Read", {"file_path": "/repo/a.py"}),
            ("Grep", {"pattern": "clave"}),
            ("WebSearch", {"query": "acp"}),
            ("WebFetch", page),
        ):
            use = {"type": "tool_use", "id": name, "name": name, "input": given}
            say(json.dumps({"type": "assistant", "message": {"content": [use]}}))
            end = {"type": "tool_result", "tool_use_id": name, "is_error": name == "Grep"}
            say(json.dumps({"type": "user", "message": {"content": [end]}}))
    if text == "escribe":
        use = {"type": "tool_use", "id": "b", "name": "Bash"}
        use["input"] = {"command": "echo $CLAVE_PRIVADA", "description": "Crear el archivo"}
        say(json.dumps({"type": "assistant", "message": {"content": [use]}}))
        try:
            Path("/repo/nuevo.py").write_text("x = 1\n")
        except OSError:
            text = "sin-permiso"
        end = {"type": "tool_result", "tool_use_id": "b", "is_error": text == "sin-permiso"}
        say(json.dumps({"type": "user", "message": {"content": [end]}}))
    for piece in ("He leído: ", " ".join([*known, text]), f" y {len(images)} imágenes"):
        event("content_block_delta", delta={"type": "text_delta", "text": piece})
        if text == "despacio":
            time.sleep(30)
    model = args[args.index("--model") + 1] if "--model" in args else "default"
    result(
        usage=usage | {"output_tokens": 8},
        modelUsage={model: {"contextWindow": 200000} if text != "sin-medida" else {}},
    )


if "logout" in args:
    note("logout")
    while (HOME / "lento").exists():
        time.sleep(0.02)
    if not (HOME / "terco").exists():
        (HOME / ACCOUNT).unlink()
elif "login" in args:
    connect()
elif "clean" in args or "delete" in args:
    note(" ".join(args))
    if (HOME / "broken").exists():
        sys.exit(1)
    for left in HOME.rglob(f"*{args[-1]}.db"):
        left.unlink()
elif "-p" in args:
    answer()
else:
    note(json.dumps({"args": args, "env": dict(os.environ), "hidden": os.listdir("/repo/.agents")}))
