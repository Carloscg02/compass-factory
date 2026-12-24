"""Backlog items as an agent reads and writes them.

Plain text with a closing mark instead of JSON: small models write it reliably, long Markdown
needs no escaping, and an answer cut halfway cannot be taken for a whole one.
"""

from __future__ import annotations

import re

from compass_factory.ports.chat import Row

_OPEN, _CLOSE = "<<<FICHA", "FICHA>>>"
_MARK = re.compile(rf"^(?:{_OPEN}|{_CLOSE})[ \t]*$", re.MULTILINE)
_LABEL = re.compile(
    r"^[#*_ ]*(t[ií]tulo|resumen|prioridad|detalles)[*_ ]*(?::[*_]*[ \t]*(.*))?$", re.IGNORECASE
)
_PRIORITY = re.compile(r"\bP[0-3]\b", re.IGNORECASE)
MAX_TITLE = 500  # What kband accepts.

_RULES = """Responde con la ficha completa en este formato exacto, con sus dos marcas:

<<<FICHA
Título: una línea
Resumen: una frase
Prioridad: P0, P1, P2 o P3
Detalles:
Markdown con el objetivo, los criterios de aceptación comprobables y lo que queda fuera
FICHA>>>

- Recoge solo lo acordado en la conversación. No inventes requisitos.
- Lo que haya quedado abierto va en un apartado «Por decidir».
- No escribas ni modifiques archivos: la ficha la guarda la persona."""


def draft_prompt(card: Row | None) -> str:
    """Ask for a new item, or for ``card`` rewritten with what has been decided."""
    if card is None:
        return f"Redacta una ficha para el backlog con lo hablado hasta ahora.\n\n{_RULES}"
    return (
        "Reescribe la ficha de esta conversación con lo que hemos decidido hasta ahora. Conserva"
        " palabra por palabra todo lo que no cambia; no resumas ni omitas apartados.\n\n"
        f"{_RULES}\n\nFicha actual:\n\n{render_card(card)}"
    )


def render_card(card: Row) -> str:
    return (
        f"{_OPEN}\nTítulo: {card['title']}\nResumen: {card['summary']}\n"
        f"Prioridad: {card['priority']}\nDetalles:\n{card['details_md']}\n{_CLOSE}"
    )


def parse_card(text: str) -> Row | None:
    """The item in an answer, or None unless every part of it has a clear place.

    An answer that was cut, holds two items, or has text where nobody would see it gives None:
    a guess could drop part of an item without anybody noticing. The one exception is a priority
    that cannot be read, which comes back empty.
    """
    text = text.replace("\r\n", "\n")
    marks = list(_MARK.finditer(text))
    if [mark[0].strip() for mark in marks] != [_OPEN, _CLOSE]:
        return None
    lines = iter(text[marks[0].end() : marks[1].start()].strip("\n").split("\n"))
    parts: dict[str, list[str]] = {"": [], "titulo": [], "resumen": [], "prioridad": []}
    field = ""
    for line in lines:
        label = _LABEL.match(line)
        if label:
            field, line = label[1].lower().replace("í", "i"), label[2] or ""
            if field == "detalles":
                # Whatever follows is the text itself, even if it looks like a label.
                parts[field] = [line, *lines]
                break
        parts[field].append(line.strip())
    title, priority = (" ".join(parts[name]).strip() for name in ("titulo", "prioridad"))
    if "detalles" not in parts or not 0 < len(title) <= MAX_TITLE:
        return None
    if any(parts[""]) or any(parts["prioridad"][1:]):
        return None
    found = _PRIORITY.findall(priority)
    return {
        "title": title,
        "summary": "\n".join(parts["resumen"]).strip(),
        "priority": found[0].upper() if len(found) == 1 else "",
        "details_md": "\n".join(parts["detalles"]).strip("\n"),
    }


def can_rewrite(card: Row) -> bool:
    """Whether this item, copied as it is by an agent, would come back whole."""
    tidy = {name: value.replace("\r\n", "\n") for name, value in card.items()}
    tidy |= {"title": tidy["title"].strip(), "summary": tidy["summary"].strip()}
    tidy["details_md"] = tidy["details_md"].strip("\n")
    return parse_card(render_card(card)) == tidy
