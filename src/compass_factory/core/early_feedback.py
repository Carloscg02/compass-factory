"""What the checks made while an agent edits found, and whether it was still there later.

Each check writes one line in the error output of the agent. Whoever reads that output sets those
lines apart, so nothing here takes part in how a turn is judged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

EVENT_MARK = "KBAND_CHECK "
RUNNER = "early_feedback"
GONE = "desaparecido"
PENDING = "pendiente_de_confirmar"
# «Line too long (103 > 100)» is the same defect when only its size changes.
_MEASURE = re.compile(r"\(\d+ > \d+\)")


def _parse(line: str) -> dict[str, Any] | None:
    try:
        event = json.loads(line)
        if event["v"] != 1 or event["status"] not in {"clean", "findings", "failed"}:
            return None
        findings = [
            {"rule": str(item["rule"]), "line": int(item["line"]), "message": str(item["message"])}
            for item in event["findings"]
        ]
        return {
            "check": str(event["check"]),
            "file": None if event["file"] is None else str(event["file"]),
            "at": float(event["at"]),
            "status": event["status"],
            "total": int(event["total"]),
            "complete": event["complete"] is True,
            "findings": findings,
        }
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return None


def is_event(text: str) -> bool:
    """Only a whole event. An error that quotes the mark has to stay where it is."""
    return text.startswith("{") and _parse(text) is not None


def _amount(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def summarize_checks(lines: Sequence[str]) -> tuple[str, str | None]:
    """Return a sentence for the thread and the detail in JSON, None when nothing was checked.

    A defect is a rule and its message in a file, however many checks repeat it or lines it moves.
    It is gone if a later check of the file, complete, does not have it. Otherwise it is pending.
    """
    events = [event for event in map(_parse, lines) if event is not None]
    defects: dict[tuple[str, str, str], dict[str, Any]] = {}
    history = []
    for number, event in enumerate(events, 1):
        file, found = event["file"], event["findings"]
        history.append(
            {
                "check": number,
                "at": event["at"],
                "tool": event["check"],
                "file": file,
                "status": event["status"],
                "total": event["total"],
                "complete": event["complete"],
                "found": [f"{item['rule']}:{item['line']}" for item in found],
            }
        )
        if event["status"] == "failed" or file is None:
            continue
        present = set()
        for item in found:
            key = (file, item["rule"], _MEASURE.sub("", item["message"]))
            present.add(key)
            defect = defects.setdefault(key, {"file": file, **item, "first_check": number})
            defect.update(item, last_check=number, state=PENDING, gone_check=None)
        if not event["complete"]:
            continue  # What is not in the list may still be in the file.
        for key, defect in defects.items():
            if key[0] == file and key not in present and defect["state"] == PENDING:
                defect.update(state=GONE, gone_check=number)

    failed = sum(event["status"] == "failed" for event in events)
    if not events:
        text = (
            "Avisos durante la edición: sin comprobaciones registradas. El agente no editó "
            "archivos cubiertos, o no admite estos avisos."
        )
    else:
        done = len(events) - failed
        files = len({event["file"] for event in events if event["status"] != "failed"})
        text = (
            f"Avisos durante la edición: {_amount(done, 'comprobación', 'comprobaciones')} en "
            f"{_amount(files, 'archivo', 'archivos')}. "
        )
        gone = sum(defect["state"] == GONE for defect in defects.values())
        if defects:
            text += (
                f"{_amount(len(defects), 'defecto distinto', 'defectos distintos')}: "
                f"{_amount(gone, 'desaparecido', 'desaparecidos')} en una comprobación posterior y "
                f"{len(defects) - gone} por confirmar."
            )
        elif any(event["status"] == "findings" for event in events):
            text += "Hubo avisos que no se pudieron leer."
        elif done:
            text += "Sin defectos."
    if failed:
        broken = _amount(failed, "comprobación no pudo", "comprobaciones no pudieron")
        text += f" {broken} ejecutarse."
    if not events:
        return text.strip(), None
    detail = {"version": 1, "defects": list(defects.values()), "checks": history}
    return text.strip(), json.dumps(detail, ensure_ascii=False, indent=1)
