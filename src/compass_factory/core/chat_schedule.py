"""When a thread that repeats has to be asked again, and what its agent is told then."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

Row = dict[str, Any]

EVERY = ("hour", "day", "weekdays", "week")
_DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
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
    return {**rule, "next_at": None if rule.get("paused") else next_time(rule, now)}


def still_due(before: Row, new: Row, now: float) -> bool:
    """Whether a time that had come is still to be done after a change that is not of the time."""
    if new["next_at"] is None or before["next_at"] is None or before["next_at"] > now:
        return False
    return all(before[key] == new[key] for key in ("every", "at", "day", "zone"))


def errand(rule: Row, now: float) -> str:
    """What the agent is asked. Without a project nobody else tells it what day it is."""
    at = datetime.fromtimestamp(now, zone_of(rule["zone"]))
    return (
        f"Esto es una tarea periódica. Ahora son las {at:%H:%M} del {_DAYS[at.weekday()]}"
        f" {at:%d-%m-%Y} ({rule['zone']}). No hay nadie delante: no preguntes, haz lo que puedas y"
        f" di lo que te haya faltado.\n\n{rule['text']}"
    )
