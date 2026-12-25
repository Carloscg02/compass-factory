"""Freeze what was agreed for an order. Later stages read it and never rewrite it."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import PurePosixPath

from compass_factory.core.criteria import parse_criteria_markdown
from compass_factory.core.models import (
    AcceptanceCriterion,
    BacklogItemRecord,
    CriteriaContract,
    DiscoverySessionRecord,
    FactoryConfig,
    StepRunRecord,
    VerificationVehicleKind,
)

VERSION = 1
RUNNER = "order_contract"
ASSISTED = "contract:assisted"
ASKED = "open_decisions"
_ANSWERS = frozenset({"approved", "feedback"})
_LABELS = {
    "resultado esperado": "outcome",
    "expected outcome": "outcome",
    "decisiones": "decisions",
    "decisiones tomadas": "decisions",
    "decisions": "decisions",
    "por decidir": "open_decisions",
    "decisiones abiertas": "open_decisions",
    "open decisions": "open_decisions",
    "superficies permitidas": "surfaces",
    "allowed surfaces": "surfaces",
    "dependencias": "dependencies",
    "requiere": "dependencies",
    "dependencies": "dependencies",
    "destino de entrega": "delivery",
    "delivery target": "delivery",
    "encargo de origen": "origin",
    "origin order": "origin",
    # Boundaries of sections that belong to other parsers.
    **dict.fromkeys(
        ("criterios", "criterios de aceptación", "acceptance criteria", "entrada", "title",
         "título", "resumen", "summary", "registro de cobertura pendiente", "pending coverage",
         "fuera de alcance", "queda fuera", "out of scope"),
        "",
    ),
}
_OPEN = tuple(label for label, name in _LABELS.items() if name == "open_decisions")
_HEADING = re.compile(r"^\s*#{1,6}\s+(.+?)\s*:?\s*$")
_BOLD = re.compile(r"^\s*(?:[-*]\s+)?\*\*([^*]+?)\s*:?\*\*\s*:?\s*(.*)$")
_PLAIN = re.compile(r"^\s*(?:[-*]\s+)?([^:*`]{2,40}):\s*(.*)$")
_CRITERION = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?(?:criterio|criterion)\s*\(", re.IGNORECASE)
_MIDLINE = re.compile(r"(?<=\S)[ \t]+(?=\*\*([^*\n]+?):?\*\*)")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_FENCE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1[ \t]*$", re.MULTILINE | re.DOTALL)
# An opening that nobody closes must not hide the rest of the order.
_COMMENT = re.compile(r"<!--(?:(?!<!--).)*?-->", re.DOTALL)
_QUOTE = re.compile(r"^\s*(?:>\s?)+")
_PATH = re.compile(r"[\w@+=$.()\[\]/-]+")
# Permissions and the origin are read literally.
_STRICT = frozenset({"surfaces", "origin"})
_OTHER_LABEL = re.compile(r"^\s*\*\*[^*]+?(?::\*\*|\*\*\s*:)")
_ONLY_PATHS = re.compile(r"(?:[\s,;.]|\b(?:y|e|and)\b)*")
_KEY = re.compile(r"(?:<!--\s*key:\s*|^Source Key:\s*)([a-z0-9][a-z0-9._-]*)", re.I | re.M)
_EMPTY = re.compile(
    r"^\(?(?:ning[uú]n[ao]?s?|nada|none|no|n/?a|no aplica|no hay|-)"
    r"(?:\s+(?:por ahora|de momento|pendientes?))?\.?\)?\.?$",
    re.IGNORECASE,
)
_PROCESS = ("specs/", "odd/", "docs/brain/")
_PROCESS_PROTECTED = ("docs/brain/architecture.md", "docs/brain/decisions/")


@dataclass(frozen=True, slots=True)
class TaskContract:
    """Agreed order. The digest ignores the channel so that equal orders are recognizable."""

    source: str
    key: str
    title: str
    outcome: str
    criteria: tuple[AcceptanceCriterion, ...]
    decisions: tuple[str, ...]
    open_decisions: tuple[str, ...]
    surfaces: tuple[str, ...]
    dependencies: tuple[str, ...]
    delivery: str
    max_calls: int
    origin: str
    order: str
    gaps: tuple[str, ...]
    version: int = VERSION

    @property
    def confirmed(self) -> bool:
        return self.source != "issue" and not self.gaps

    @property
    def declared(self) -> bool:
        """Something beyond a title was agreed."""
        return bool(
            self.outcome or self.criteria or self.decisions or self.open_decisions or self.surfaces
        )

    @property
    def digest(self) -> str:
        body = {k: v for k, v in asdict(self).items() if k not in {"source", "order"}}
        for criterion in body["criteria"]:
            criterion.pop("source_stage")
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _label(text: str) -> str | None:
    name = " ".join(text.split()).casefold()
    # "Por decidir antes de empezar" still announces a question.
    return "open_decisions" if name.startswith(_OPEN) else _LABELS.get(name)


def _visible_lines(text: str) -> list[tuple[str, str]]:
    """Lines without comments, marked as `quote` or `code` when they only repeat other text."""
    marked = _FENCE.sub(
        lambda m: "\n".join("\0" + line for line in m[0].splitlines()[1:-1]),
        _COMMENT.sub("", text),
    )
    lines: list[tuple[str, str]] = []
    for line in marked.splitlines():
        if line.startswith("\0"):
            lines.append((line[1:], "code"))
            continue
        quote = _QUOTE.match(line)
        line = _MIDLINE.sub(lambda m: m[0] if _label(m[1]) is None else "\n", line[quote.end():]
                            if quote else line)
        lines.extend((part, "quote" if quote else "") for part in line.split("\n"))
    return lines


def _sections(text: str) -> dict[str, list[str]]:
    """Read labelled sections written as headings, bold labels or `Label: value` lines.

    What grants something ends at the first doubt. Everything else keeps its loose text, because
    losing a question is worse than asking one too many.
    """
    found: dict[str, list[str]] = {}
    current, level, outer = "", 0, 2
    titled = inline = bulleted = gap = False
    for line, origin in _visible_lines(text):
        if not line.strip():
            gap = True
            continue
        value, bullet = line, bool(_BULLET.match(line))
        strict = current in _STRICT
        nothing = bool(found.get(current)) and not _entries(found[current])
        inside = current == "open_decisions" and not nothing
        heading = _HEADING.match(line) if origin != "code" else None
        depth = len(line.lstrip()) - len(line.lstrip().lstrip("#")) if heading else 0
        match = None if origin == "code" or heading else _BOLD.match(line) or _PLAIN.match(line)
        name = _label(match[1]) if match else None
        if heading and (not inside or depth <= level or _label(heading[1])):
            current, value, level, outer = _label(heading[1]) or "", "", depth, max(depth, 2)
            titled, inline, bulleted = True, False, False
            if current == "open_decisions" and _LABELS.get(heading[1].casefold()) != current:
                value = heading[1]  # The title already asks something.
        elif origin != "code" and _CRITERION.match(line):
            current = ""
        elif name is not None and not (inside and bullet and not bulleted):
            current, value, level, bulleted = name, match[2], outer, bullet
            titled, inline = False, bool(value.strip())
        elif (nothing and (gap or _OTHER_LABEL.match(line))) or (
            strict
            and not titled
            and (
                _OTHER_LABEL.match(line)
                or (gap and (inline or (found.get(current) and not bullet)))
            )
        ):
            current = ""
        gap = False
        if origin and name in _STRICT:
            current = ""
        if current:
            found.setdefault(current, [])
            entry = _BULLET.sub("", value).strip()
            if origin and strict:
                entry = f"> {entry}"  # Not a path, so nothing after it is granted.
            if entry:
                found[current].append(entry)
    return found


def _entries(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if not _EMPTY.match(value)))


def _surfaces(values: Sequence[str]) -> tuple[tuple[str, ...], list[str]]:
    """Accept only lists of concrete relative paths.

    Any other wording may be forbidding what follows, so nothing after it counts.
    """
    paths: list[str] = []
    for value in _entries(values):
        quoted = re.findall(r"`([^`]+)`", value)
        if quoted and not _ONLY_PATHS.fullmatch(re.sub(r"`[^`]+`", "", value)):
            return tuple(dict.fromkeys(paths)), [value]
        named = quoted or re.split(r"\s*,\s*", value.rstrip("., "))
        valid = [
            re.sub(r"/\*{1,2}$", "/", raw.strip().replace("\\", "/").removeprefix("./"))
            for raw in named
        ]
        for raw, path in zip(named, valid, strict=True):
            parts = PurePosixPath(path).parts
            if (
                not parts
                or path.startswith("/")
                or ".." in parts
                or not _PATH.fullmatch(path)
                or not (quoted or "/" in path or "." in path)
            ):
                return tuple(dict.fromkeys(paths)), [raw or value]
        paths.extend(valid)
    return tuple(dict.fromkeys(paths)), []


def _merge(agreed: str, refined: str) -> dict[str, list[str]]:
    """The confirmed brief refines the item. What it leaves out or empty is still agreed."""
    return {**_sections(agreed), **{k: v for k, v in _sections(refined).items() if v}}


def _origin(text: str) -> str:
    """A split writes its marker at the end."""
    return " ".join(_entries(_sections(text).get("origin", ()))[-1:]).strip("`. ")


def build_contract(
    title: str,
    agreed: str | None,
    config: FactoryConfig,
    *,
    source: str,
    refined: str | None = None,
    key: str | None = None,
    invariants: Sequence[str] = (),
) -> TaskContract:
    """Derive the contract from text a person agreed on. No inference."""
    agreed, refined = (agreed or "").strip(), (refined or "").strip()
    sections = _merge(agreed, refined)
    merged: dict[str, AcceptanceCriterion] = {}
    issues: list[str] = []
    for text in filter(None, (agreed, refined)):
        parsed = parse_criteria_markdown(
            _COMMENT.sub("", text), source_stage="contract", available_invariants=invariants
        )
        merged.update({criterion.id: criterion for criterion in parsed.criteria})
        issues = [i for i in issues if i.split(":", 1)[0] not in merged]
        issues.extend(parsed.validation_issues)
    surfaces, rejected = _surfaces(sections.get("surfaces", ()))
    outcome = " ".join(_entries(sections.get("outcome", ())))
    open_decisions = _entries(sections.get("open_decisions", ()))
    gaps = []
    if not outcome:
        gaps.append("Falta el resultado esperado.")
    if not any(criterion.essential for criterion in merged.values()):
        gaps.append("Falta al menos un criterio esencial con su forma de comprobarlo.")
    gaps.extend(f"Criterio sin validar: {issue}" for issue in dict.fromkeys(issues))
    if open_decisions:
        gaps.append("Quedan decisiones abiertas.")
    elif "open_decisions" in sections and not sections["open_decisions"]:
        gaps.append("El apartado «Por decidir» está vacío. Escribe «ninguna» si no queda nada.")
    if not surfaces:
        gaps.append("Faltan las superficies permitidas.")
    gaps.extend(f"Superficie no válida: {path}" for path in rejected)
    found = _KEY.search(f"{agreed}\n{refined}")
    delivery = " ".join(_entries(sections.get("delivery", ())))
    if delivery:
        gaps.append("El destino de entrega es propio. Decide tú cuándo fusionar.")
    else:
        target = config.delivery
        delivery = f"PR contra {target.base_branch or 'la rama principal'}"
        if not target.enabled:
            delivery = "Rama local"
    return TaskContract(
        source=source,
        key=(key or (found[1] if found else "")).strip(),
        title=title.strip(),
        outcome=outcome,
        criteria=tuple(merged[name] for name in sorted(merged)),
        decisions=_entries(sections.get("decisions", ())),
        open_decisions=open_decisions,
        surfaces=surfaces,
        dependencies=_entries(sections.get("dependencies", ())),
        delivery=delivery,
        max_calls=config.budget.max_order_calls,
        origin=_origin(agreed) or _origin(refined),
        order=agreed,
        gaps=tuple(gaps),
    )


def contract_for_order(
    title: str,
    context_brief: str | None,
    config: FactoryConfig,
    *,
    item: BacklogItemRecord | None = None,
    session: DiscoverySessionRecord | None = None,
    from_issue: bool = False,
    invariants: Sequence[str] = (),
) -> TaskContract:
    """Read the agreed text of an order, whichever channel launches it."""
    agreed = context_brief
    source = "issue" if from_issue else "brief"
    if not from_issue and (item is not None or session is not None):
        source = "discovery" if session is not None else "item"
        agreed = order_text(item) if item is not None else session.initial_idea
    return build_contract(
        title,
        agreed,
        config,
        source=source,
        refined=session.latest_brief if session is not None else None,
        key=(item.source_key or item.item_id) if item is not None else None,
        invariants=invariants,
    )


def serialize_contract(contract: TaskContract) -> str:
    return json.dumps(asdict(contract), ensure_ascii=False)


def load_contract(raw: str | None) -> TaskContract | None:
    """Tasks from earlier versions have none. An unreadable one grants nothing either."""
    try:
        data = json.loads(raw or "")
        if data["version"] != VERSION:
            return None
        data["criteria"] = tuple(
            AcceptanceCriterion(
                **{**row, "vehicle_kind": VerificationVehicleKind(row["vehicle_kind"])}
            )
            for row in data["criteria"]
        )
        for name in ("decisions", "open_decisions", "surfaces", "dependencies", "gaps"):
            data[name] = tuple(data[name])
        return TaskContract(**data)
    except (KeyError, TypeError, ValueError):
        return None


def protect_criteria(
    contract: TaskContract | None, planned: CriteriaContract
) -> tuple[CriteriaContract, tuple[str, ...]]:
    """A plan may choose how to test an essential criterion, not weaken or drop it."""
    kinds = VerificationVehicleKind
    tests = {kinds.EXISTING_TEST, kinds.NEW_SEAM_TEST, kinds.INVARIANT}
    agreed = {c.id: c for c in contract.criteria if c.essential} if contract else {}
    restored, result = [], []
    for criterion in planned.criteria:
        frozen = agreed.pop(criterion.id, None)
        if frozen is not None:
            weaker = (
                criterion.vehicle_kind is kinds.MANUAL_ONLY
                or (frozen.vehicle_kind in tests and criterion.vehicle_kind not in tests)
                or (
                    frozen.vehicle_kind is kinds.INVARIANT
                    and criterion.invariant_id != frozen.invariant_id
                )
            )
            kept = frozen if weaker else replace(
                criterion, criterion=frozen.criterion, essential=True
            )
            if (
                (weaker and criterion.vehicle_kind is not frozen.vehicle_kind)
                or (weaker and criterion.invariant_id != frozen.invariant_id)
                or not criterion.essential
                or " ".join(criterion.criterion.split()) != " ".join(frozen.criterion.split())
            ):
                restored.append(criterion.id)
            criterion = kept
        result.append(criterion)
    restored.extend(agreed)
    result.extend(agreed.values())
    if not restored:
        return replace(planned, criteria=tuple(result)), ()
    return replace(planned, criteria=tuple(result)), tuple(sorted(restored))


def _within(path: str, surfaces: Sequence[str]) -> bool:
    return any(path == s.rstrip("/") or path.startswith(s.rstrip("/") + "/") for s in surfaces)


def outside_surfaces(contract: TaskContract | None, changed: Sequence[str]) -> tuple[str, ...]:
    """Files that nobody authorized. Without declared surfaces there is nothing to compare."""
    if contract is None or not contract.surfaces:
        return ()
    return tuple(
        path
        for path in sorted(set(changed))
        if not _within(path, contract.surfaces)
        and not (_within(path, _PROCESS) and not _within(path, _PROCESS_PROTECTED))
    )


def contract_rules(
    contract: TaskContract | None, changed: Sequence[str], *, autonomous: bool
) -> tuple[str, ...]:
    """Reasons to ask a person before delivering."""
    rules = [f"contract:outside-scope:{path}" for path in outside_surfaces(contract, changed)]
    if autonomous and (contract is None or not contract.confirmed):
        rules.append(ASSISTED)
    return tuple(rules)


def format_contract(
    contract: TaskContract | None, steps: Sequence[StepRunRecord] = ()
) -> str:
    """Tell agents what is fixed. Plain orders without agreed terms add nothing."""
    if contract is None or not contract.declared:
        return ""
    lines = ["Frozen order contract (agreed by the operator, you cannot change it):"]
    for label, values in (
        ("Expected outcome", (contract.outcome,)),
        ("Decisions already taken", contract.decisions),
        ("Allowed surfaces", contract.surfaces),
        ("Depends on", contract.dependencies),
        ("Delivery target", (contract.delivery,)),
    ):
        values = tuple(filter(None, values))
        if values:
            lines.append(f"- {label}: {'; '.join(values)}")
    if contract.open_decisions:
        lines.append(f"- Left open at launch: {'; '.join(contract.open_decisions)}")
        if answered := _answer(steps):
            asked, answer = answered
            lines.append(f"- Asked to the operator: {asked.summary}")
            lines.append(f"- Operator answer to what was open: {answer.summary}")
        else:
            lines.append(
                "- The factory asks the operator about what is open before the build. Plan around "
                "it and do not raise it again with NEEDS_HUMAN_DECISION."
            )
    lines.append(
        "It prevails over any later spec or plan. Essential criteria cannot be dropped, reworded "
        "or made optional, and other surfaces are not authorized. If the order cannot be met "
        "within it, say so explicitly instead of widening it."
    )
    return "\n".join(lines)


def _answer(steps: Sequence[StepRunRecord]) -> tuple[StepRunRecord, StepRunRecord] | None:
    """Question and its immediate reply. A later approval answers something else."""
    for asked, reply in zip(steps, steps[1:], strict=False):
        if (
            is_open_question(asked)
            and reply.runner == "human_governance"
            and reply.status in _ANSWERS
        ):
            return asked, reply
    return None


def is_open_question(step: StepRunRecord) -> bool:
    return step.runner == RUNNER and step.status == ASKED


def awaits_open_decisions(contract: TaskContract | None, steps: Sequence[StepRunRecord]) -> bool:
    """The operator has not answered yet what the order left undecided."""
    return bool(contract and contract.open_decisions) and _answer(steps) is None


def format_open_decisions(contract: TaskContract) -> str:
    return "Falta decidir antes de implementar:\n" + "\n".join(
        f"- {item}" for item in contract.open_decisions
    )


def order_text(item: BacklogItemRecord) -> str:
    return f"{item.summary.strip()}\n\n{item.details_md.strip()}".strip()


def describe_change(contract: TaskContract | None, item: BacklogItemRecord | None) -> str | None:
    """Difference between the frozen order and its item today."""
    if contract is None or item is None or contract.source not in {"item", "discovery"}:
        return None
    before = f"{contract.title}\n{contract.order}".splitlines()
    after = f"{item.title.strip()}\n{order_text(item)}".splitlines()
    if before == after:
        return None
    return "\n".join(
        difflib.unified_diff(before, after, "encargo congelado", "ficha actual", lineterm="", n=1)
    )


_ORIGIN_LINE = re.compile(r"^\s*\*\*Encargo de origen:?\*\*.*\n?", re.IGNORECASE | re.MULTILINE)


def with_origin(details_md: str, item: BacklogItemRecord) -> str:
    """Link a part to its order. Parts of a part keep the first one."""
    sections = _sections(order_text(item))
    first = _origin(order_text(item))
    details = _ORIGIN_LINE.sub("", details_md).strip()
    pending = _entries(sections.get("open_decisions", ()))
    if pending and not _sections(details).get("open_decisions"):
        # Only an explicit "ninguna" closes what the order left open.
        details += "\n\n**Por decidir:**\n" + "\n".join(f"- {entry}" for entry in pending)
    marker = f"**Encargo de origen:** `{first or item.source_key or item.item_id}`"
    return f"{details}\n\n{marker}".strip()


def uncovered_criteria(origin: str, parts: Sequence[str]) -> tuple[str, ...]:
    """Criteria of an order that no part of its split keeps, or that nobody can compare."""

    def essential(text: str) -> dict[str, str]:
        parsed = parse_criteria_markdown(text).criteria
        return {c.id: " ".join(c.criterion.split()) for c in parsed if c.essential}

    kept = {text for part in parts for text in essential(part).values()}
    lost = [name for name, text in essential(origin).items() if text not in kept]
    invalid = parse_criteria_markdown(origin).validation_issues
    return tuple(dict.fromkeys([*lost, *(issue.split(":", 1)[0] for issue in invalid)]))
