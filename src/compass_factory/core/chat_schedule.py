"""When a thread that repeats has to be asked again, and what its agent is told then."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

Row = dict[str, Any]

EVERY = ("hour", "day", "weekdays", "week")
_DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
RETRY_SECS = 60
_MOST_MINUTES = 180  # Until the next hour, even if a zone moves its clock meanwhile.


def zone_of(name: str) -> ZoneInfo:
    """ValueError if there is none with that name."""
    try:
        return ZoneInfo(name)
    except (LookupError, OSError) as exc:
        raise ValueError("unknown time zone") from exc


def next_time(rule: Row, after: float) -> float:
    """The first time after that one, by the clock of the person.

    ``every`` is one of ``EVERY``, ``at`` is HH:MM (each hour only its minute counts) and ``day``
    is the one of the week, from Monday. An hour that the clock skips is done right after, and
    one that it repeats is done once.
    """
    zone = zone_of(rule["zone"])
    hour, minute = map(int, rule["at"].split(":"))
    if rule["every"] == "hour":
        start = int(after) // 60 * 60
        for ahead in range(1, _MOST_MINUTES + 1):
            if datetime.fromtimestamp(start + ahead * 60, zone).minute == minute:
                return float(start + ahead * 60)
    today = datetime.fromtimestamp(after, zone).date()
    for ahead in range(9):
        day = today + timedelta(days=ahead)
        wanted = {
            "day": True,
            "weekdays": day.weekday() < 5,
            "week": day.weekday() == rule.get("day", 0),
        }
        when = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).timestamp()
        if wanted.get(rule["every"]) and when > after:
            return when
    raise ValueError("this never happens")


def planned(rule: Row | None, now: float) -> Row | None:
    """The same rule with its next time, or without any while it is paused."""
    if rule is None:
        return None
    kept = {key: value for key, value in rule.items() if key not in ("retry", "untold")}
    return {**kept, "next_at": None if rule.get("paused") else next_time(rule, now)}


def still_due(before: Row, new: Row, now: float) -> bool:
    """Whether a time that had come, or its second try, is still to be done after a change that is
    not of the time."""
    if new["next_at"] is None or before["next_at"] is None:
        return False
    if before["next_at"] > now and not before.get("retry"):
        return False
    return all(before[key] == new[key] for key in ("every", "at", "day", "zone"))


def again(rule: Row | None, now: float) -> Row | None:
    """The same rule to be done once more in a moment, or None if its next time is as near."""
    if rule is None or rule.get("retry") or rule["next_at"] is None:
        return None
    soon = float(int(now) + RETRY_SECS)
    return {**rule, "next_at": soon, "retry": True} if soon < rule["next_at"] else None


def in_words(rule: Row) -> str:
    """When it repeats, for the agent."""
    if rule["every"] == "hour":
        return f"cada hora, en el minuto {rule['at'][3:]}"
    days = {
        "day": "cada día",
        "weekdays": "de lunes a viernes",
        "week": f"cada {_DAYS[rule.get('day', 0)]}",
    }
    return f"{days[rule['every']]} a las {rule['at']} ({rule['zone']})"


def errand(rule: Row, now: float) -> str:
    """What the agent is asked. Without a project nobody else tells it what day it is."""
    at = datetime.fromtimestamp(now, zone_of(rule["zone"]))
    return (
        f"Esto es una tarea periódica que kband ya tiene programada {in_words(rule)}: kband te la"
        " manda a su hora, así que no tienes que programar nada ni decir que no puedes. Haz ahora"
        f" lo que toca esta vez. Son las {at:%H:%M} del {_DAYS[at.weekday()]} {at:%d-%m-%Y}"
        f" ({rule['zone']}). No hay nadie delante: no preguntes, haz lo que puedas y di lo que te"
        " haya faltado. Entrega el resultado directamente, sin hablar de la programación. Si el"
        " historial tiene resultados de otras veces, no los repitas como si fueran nuevos, y ten"
        " en cuenta lo que la persona haya comentado de ellos. Las instrucciones de la tarea"
        f" son:\n\n{rule['text']}"
    )


def aside(rule: Row, text: str) -> str:
    """What the person writes in a thread that repeats, for an agent that would not know it."""
    state = "en pausa" if rule.get("paused") else "programada"
    return (
        f"Este hilo tiene una tarea periódica {state}, {in_words(rule)}: «{rule['text'][:500]}»."
        " La manda kband a su hora, no tú. Si la persona quiere cambiarla, pausarla o quitarla, se"
        " hace en las opciones del hilo. Lo que sigue lo escribe la persona ahora.\n\n"
        f"{text}"
    )
