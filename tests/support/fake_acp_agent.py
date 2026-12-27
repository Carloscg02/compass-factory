"""Scripted ACP agent. The first word of the prompt picks the behaviour; no model, no quota."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

STATE = Path(os.environ["FAKE_STATE"])
CANCEL = threading.Event()
LOCK = threading.Lock()
ANSWERS: dict[int, dict] = {}


def send(frame):
    with LOCK:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **frame}) + "\n")
        sys.stdout.flush()


def update(sid, **fields):
    send({"method": "session/update", "params": {"sessionId": sid, "update": fields}})


def say(sid, text, kind="agent_message_chunk", **more):
    update(sid, sessionUpdate=kind, content={"type": "text", "text": text}, **more)


def prompt(rid, sid, text, images):
    CANCEL.clear()
    path = STATE / f"fake-{sid}.json"
    memory = json.loads(path.read_text()) if path.exists() else []
    if text.startswith(("Puedes buscar en la web", "Esta conversación no trata de ningún")):
        # What kband says once for each session, apart: it is not of the conversation.
        rules, _, text = text.partition("\n\n---\n")
        with open(STATE / "rules.txt", "a") as file:
            file.write(rules + "\n====\n")
    memory.append(text)
    path.write_text(json.dumps(memory))
    ask = text.rsplit("---\n", 1)[-1].strip()
    if ask.startswith(("Esto es una tarea periódica", "Este hilo tiene una tarea periódica")):
        ask = ask.partition("\n\n")[2]  # What kband says first, for the agent.
    word, _, arg = ask.partition(" ")
    stop = "end_turn"
    if images:
        model = (STATE / "model.txt").read_text()
        kinds = " ".join(f"{i['mimeType']}:{len(i['data'])}" for i in images)
        say(sid, f"Veo {len(images)} con {model}: {kinds} | {ask}")
    elif word == "eco":
        # eco <chunks> <ms>
        count, ms = (int(x) for x in arg.split())
        for n in range(count):
            if CANCEL.is_set():
                stop = "cancelled"
                break
            say(sid, f"{n}·🙂 ")
            time.sleep(ms / 1000)
    elif word == "partido":
        # A JavaScript agent may cut an emoji in half between two chunks, or never finish it.
        for part in ("a\ud83d", "\ude42b", "c\ud83d"):
            say(sid, part)
            time.sleep(0.05)
        update(
            sid,
            sessionUpdate="tool_call",
            toolCallId="t",
            title="Leer \ud83d.md",
            kind="read",
            status="completed",
            locations=[{"path": "/repo/\ud83d.md"}],
        )
        say(sid, "fin\ud83d")
    elif word == "raro":
        send({"method": "session/update", "params": {"sessionId": sid, "update": ["roto"]}})
        send({"method": "session/update", "params": "roto"})
        say(sid, "sigue")
    elif word == "error":
        CANCEL.wait(20)
        send({"id": rid, "error": {"code": -1, "message": "abortado"}})
        return
    elif word == "sin-cuenta":
        send({"id": rid, "error": {"code": -32000, "message": "Authentication required"}})
        return
    elif word == "ruta":
        root = json.loads((STATE / "cwd.json").read_text())
        update(
            sid,
            sessionUpdate="tool_call",
            toolCallId="r",
            title=f"{root}/src/a.py",
            kind="read",
            status="completed",
            locations=[{"path": f"{root}/src/a.py"}],
        )
    elif word == "muere":
        say(sid, "antes del corte")
        time.sleep(0.15)
        os._exit(9)
    elif word == "pasos":
        say(sid, "me quedé a medias")
        stop = "max_turn_requests"
    elif word == "cuelga":
        say(sid, "sigo aquí")
        time.sleep(600)
    elif word == "recuerda":
        say(sid, " | ".join(memory))
    elif word == "herramienta":
        tid = uuid.uuid4().hex
        update(
            sid,
            sessionUpdate="tool_call",
            toolCallId=tid,
            title="Leer README.md",
            kind="read",
            status="pending",
            rawInput={"secreto": "no-guardar"},
        )
        time.sleep(0.05)
        update(
            sid,
            sessionUpdate="tool_call_update",
            toolCallId=tid,
            status="completed",
            rawOutput={"output": "no-guardar"},
        )
        say(sid, "Leído.")
    elif word == "permiso":
        tid = uuid.uuid4().hex
        update(
            sid,
            sessionUpdate="tool_call",
            toolCallId=tid,
            title="Escribir a.txt",
            kind="edit",
            status="pending",
        )
        send(
            {
                "id": 900,
                "method": "session/request_permission",
                "params": {
                    "sessionId": sid,
                    "toolCall": {"toolCallId": tid},
                    "options": [
                        {"optionId": "si", "kind": "allow_once"},
                        {"optionId": "no", "kind": "reject_once"},
                    ],
                },
            }
        )
        while 900 not in ANSWERS:
            time.sleep(0.01)
        say(sid, "respuesta: " + ANSWERS.pop(900)["outcome"].get("optionId", "cancelado"))
    elif word == "markdown":
        for part in MARKDOWN.split(" "):
            say(sid, part + " ")
            time.sleep(0.004)
    elif word in ("Redacta", "Reescribe"):
        before = " ".join(memory)
        if "ficha-dos-mensajes" in before:
            for title in ("Primera", "Segunda"):
                say(sid, CARD.replace("Avisar al terminar", title), messageId=title)
        else:
            for part in card(word, text, before).split(" "):
                say(sid, part + " ")
                time.sleep(0.002)
        if "ficha-y-sigue" in before and CANCEL.wait(20):
            stop = "cancelled"
    elif word == "trabaja":
        # trabaja <text>: it writes only where it has been let to.
        if os.environ.get("FAKE_WORKS"):
            root = Path(os.environ["FAKE_WORKS"])
            (root / "nuevo.py").write_text(f"print({arg!r})\n")
            if (root / "README.md").exists():
                (root / "README.md").write_text(f"# Demo\n\n{arg}\n")
            if arg == "y deja algo en marcha":
                # A program of its own that goes on writing after the answer.
                write = "while sleep 0.05; do date +%N > sigue.txt; done"
                subprocess.Popen(["sh", "-c", write], cwd=root, stdout=subprocess.DEVNULL)
                time.sleep(0.2)
            say(sid, "Hecho.")
        else:
            say(sid, "Solo leo.")
    elif word == "piensa":
        for part in "Miro primero el código. Luego respondo.".split(" "):
            say(sid, part + " ", "agent_thought_chunk")
            time.sleep(0.02)
        say(sid, "Listo.")
    else:
        say(sid, f"Recibido: {ask}")
    send({"method": "_auth/status_update", "params": {"email": "alguien@example.com"}})
    send({"id": rid, "result": {"stopReason": stop, "usage": {"totalTokens": 42}}})


MARKDOWN = """## Dónde se decide

La cola vive en `core/worker.py`. Tres piezas:

- **Worker**: toma una tarea y la ejecuta.
- **Orquestador**: avanza por etapas.
- **Almacén**: guarda el estado en SQLite.

```python
def claim(store):
    task = store.next_queued()
    return task if task else None
```

El límite es *una tarea a la vez*."""


def card(word, text, memory):
    """A proposal in the format kband asks for. An earlier message can ask for a wrong one."""
    if "ficha-sin-formato" in memory:
        return "Claro, la ficha trataría de avisar al terminar."
    if "ficha-cortada" in memory:
        return "<<<FICHA\nTítulo: Avisar al terminar\nDetalles:\n- Un aviso"
    if "ficha-sin-prioridad" in memory:
        return CARD.replace("P1", "la de siempre")
    if word == "Reescribe":
        current = text.rsplit("<<<FICHA\n", 1)[1].rsplit("\nFICHA>>>", 1)[0]
        return f"Añado el aviso.\n\n<<<FICHA\n{current}\n- Avisar al terminar.\nFICHA>>>"
    return CARD


CARD = """Esto es lo hablado:

<<<FICHA
Título: Avisar al terminar
Resumen: Un aviso cuando acaba una tarea.
Prioridad: P1
Detalles:
## Objetivo
Saber que una tarea ha acabado sin mirar la pantalla.

## Criterios
- Llega un aviso al terminar.
FICHA>>>"""


def note(what):
    with (STATE / "options.jsonl").open("a") as file:
        file.write(json.dumps(what) + "\n")


EFFORT = {
    "id": "effort",
    "category": "thought_level",
    "currentValue": "low",
    "options": [{"value": "low", "name": "Bajo"}, {"value": "high", "name": "Alto"}],
}


def options(model):
    (STATE / "model.txt").write_text(model)
    return {
        "configOptions": [
            {"id": "mode", "category": "mode", "currentValue": "x", "options": [{"value": "auto"}]},
            {
                "id": "model",
                "category": "model",
                "currentValue": model,
                # In groups, as some do.
                "options": [
                    {"group": "g", "options": [{"value": "fake/ciego", "name": "Ciego"}]},
                    {"value": "fake/listo", "name": "El más capaz"},
                    {"value": "fake/simple", "name": "Simple"},
                    {"value": "no-existe", "name": "Retirado"},
                ],
            },
            # Nothing of this makes sense, and nothing may break.
            "basura",
            {"category": ["model"]},
            {"id": 3, "category": "model", "options": "x"},
            *([] if model == "fake/simple" else [EFFORT]),
        ]
    }


def main():
    for line in sys.stdin:
        frame = json.loads(line)
        method, params, rid = frame.get("method"), frame.get("params") or {}, frame.get("id")
        if "_meta" in params:
            note({"_meta": params["_meta"]})
        if method == "initialize":
            time.sleep(float(os.environ.get("FAKE_START_DELAY", "0")))
            send(
                {
                    "id": rid,
                    "result": {
                        "protocolVersion": 1,
                        "agentCapabilities": {"sessionCapabilities": {"resume": {}}},
                    },
                }
            )
        elif method == "session/new":
            sid = uuid.uuid4().hex
            (STATE / "cwd.json").write_text(json.dumps(params["cwd"]))
            (STATE / f"fake-{sid}.json").write_text("[]")
            send({"id": rid, "result": {"sessionId": sid, **options("fake/ciego")}})
        elif method == "session/set_config_option":
            note([params["configId"], params["value"]])
            if params["value"] == "no-existe":
                send({"id": rid, "error": {"code": -32602, "message": "unknown value"}})
            elif params["configId"] == "model":
                send({"id": rid, "result": options(params["value"])})
            else:
                send({"id": rid, "result": {}})
        elif method == "session/resume":
            if (STATE / f"fake-{params['sessionId']}.json").exists():
                send({"id": rid, "result": options("fake/ciego")})
            else:
                send({"id": rid, "error": {"code": -32002, "message": "session not found"}})
        elif method == "session/prompt":
            if params["prompt"][0]["text"].endswith("inmune"):
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
            threading.Thread(
                target=prompt,
                daemon=True,
                args=(rid, params["sessionId"], params["prompt"][0]["text"], params["prompt"][1:]),
            ).start()
        elif method == "session/cancel":
            CANCEL.set()
        elif method is None:
            ANSWERS[rid] = frame["result"]


main()
