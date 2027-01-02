"""What a person agreed for an order. Text guides the agents. Only a confirmed contract authorizes.

The `contrato` block of an item, the answer of Discovery and the request of kband share the same
closed fields. Everything read from text is a draft: it may restrict a task, never grant anything.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import PurePosixPath

import yaml

from compass_factory.core.backlog_link import content_rev
from compass_factory.core.criteria import (
    CriteriaContractError,
    FencedBlock,
    _parse_criteria_markdown_details,
    _same_criterion_content,
    _with_literal_target_required,
    criterion_from_fields,
    extract_pending_coverage_section,
    finalize_pending_coverage,
    merge_criteria_contracts,
    parse_criteria_markdown,
    parse_verification_vehicle,
    scan_fenced_blocks,
    visual_capture_problem,
    visual_capture_slugs,
)
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.merge_governance import (
    is_valid_human_actor,
    match_protected_surface,
)
from compass_factory.core.models import (
    AcceptanceCriterion,
    BacklogItemRecord,
    BacklogSplitProposal,
    CriteriaContract,
    DiscoverySessionRecord,
    FactoryConfig,
    StepRunRecord,
    VerificationVehicleKind,
)

VERSION = 2
RUNNER = "order_contract"
ASSISTED = "contract:assisted"
STALE = "contract:stale-evidence"
# Rules that name a file of the candidate.
PATH_RULES = ("contract:forbidden:", "contract:outside-scope:")
ASKED = "open_decisions"
ANSWER = "answer"
# Channels that show the whole contract and send back exactly what was shown.
CONFIRMING_CHANNELS = frozenset({"web"})

# Discovery and the guide of the operator show this same example.
CONTRACT_TEMPLATE = """```contrato
version: 2
resultado: <what the user will be able to see or do>
criterios:
  - id: CA-1
    texto: <binary observable criterion>
    prueba: new-seam-test
    objetivo: "<exact test: tests/test_x.py::test_name or web/x.test.ts::full title>"
    # visual-check: objetivo "capture:<slug>" or "capture:<slug-a>,capture:<slug-b>"
    esencial: sí
decisiones:
  - pregunta: <product choice>
    respuesta: <what the user answered, or empty>
alcance:
  permitir: [<path>]
  prohibir: []
dependencias: []
```"""

_ANSWERS = frozenset({"approved", "feedback"})
_MAX_BLOCK, _MAX_ITEMS, _MAX_TEXT = 20_000, 50, 2_000
_BLOCK = re.compile(
    r"^[ \t]*```contrato[ \t]*\n(.*?)^[ \t]*```[ \t]*(?:\n|\Z)", re.MULTILINE | re.DOTALL
)
_OPENING = re.compile(r"^[ \t]*```contrato\b", re.MULTILINE)
_PLANNER_CONTRACT_HEADING = re.compile(
    r"^[ \t]*#{1,6}[ \t]+(?:\d+(?:\.\d+)*[.)]?[ \t]+)?"
    r"Criteria Verification Contract(?:[ \t]*:)?[ \t]*$",
    re.IGNORECASE | re.ASCII,
)
_CRITERION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
_KEY = re.compile(r"(?:<!--\s*key:\s*|^Source Key:\s*)([a-z0-9][a-z0-9._-]*)", re.I | re.M)
_MAYBE_OPEN = re.compile(r"¿|\?\s*$|por decidir|pendiente de decidir|\bTBD\b", re.IGNORECASE)
_PROCESS = ("specs", "odd", "docs/brain")
_YES = {"true": True, "sí": True, "si": True, "false": False, "no": False}


class _BlockLoader(yaml.BaseLoader):
    """Every scalar stays as text: `respuesta: no` is an answer, not a boolean."""

    def compose_node(self, parent, index):
        # An alias can turn a short block into gigabytes.
        if self.check_event(yaml.AliasEvent):
            raise ContractFormatError("no se admiten alias de YAML.")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        found = super().construct_mapping(node, deep=deep)
        if len(found) != len(node.value):
            raise ContractFormatError("hay un campo repetido.")
        return found


class ContractFormatError(ValueError):
    """The terms do not have the agreed fields. Nothing of them is used."""


class ContractIncompleteError(ValueError):
    """The terms can be read but leave something that a person has to settle."""


class ContractConflictError(InvalidStateTransitionError):
    """What the person saw is not what would be frozen now."""


@dataclass(frozen=True, slots=True)
class Criterion:
    id: str
    text: str
    proof: str = ""
    target: str = ""
    essential: bool = True


@dataclass(frozen=True, slots=True)
class Decision:
    question: str
    answer: str = ""


@dataclass(frozen=True, slots=True)
class Terms:
    """What a person can change before launching."""

    outcome: str = ""
    criteria: tuple[Criterion, ...] = ()
    decisions: tuple[Decision, ...] = ()
    allowed: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()

    @property
    def open_questions(self) -> tuple[str, ...]:
        return tuple(d.question for d in self.decisions if not d.answer)


@dataclass(frozen=True, slots=True)
class Agreement:
    """What a channel showed to a person and what they did with it."""

    terms: Mapping
    digest: str
    source_rev: str
    confirm: bool
    by: str


@dataclass(frozen=True, slots=True)
class Confirmation:
    by: str
    at: str
    digest: str
    source_rev: str


@dataclass(frozen=True, slots=True)
class TaskContract:
    """Order frozen at launch. The digest ignores the channel and the original text."""

    source: str
    key: str
    title: str
    terms: Terms
    max_calls: int
    order: str
    # Settings of the factory when it was shown. They are a ceiling, never a permission.
    publish: bool = False
    base_branch: str = ""
    automatic_merge: bool = False
    # A person had these settings in front when launching, confirmed or not.
    shown: bool = False
    notes: tuple[str, ...] = ()
    # First order that this one is a part of. Only the factory writes it.
    origin: str = ""
    confirmation: Confirmation | None = None
    version: int = VERSION

    @property
    def digest(self) -> str:
        body = [
            self.version, self.key, self.title, dump_terms(self.terms), self.max_calls,
            self.publish, self.base_branch, self.automatic_merge,
        ]
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    @property
    def delivery(self) -> str:
        if not self.publish:
            return "Rama local, sin PR"
        return f"PR contra {self.base_branch or 'la rama principal'}"

    @property
    def confirmed(self) -> bool:
        """A person agreed to exactly these terms. It never authorizes a merge by itself."""
        return self.confirmation is not None and self.confirmation.digest == self.digest


# Reading ----------------------------------------------------------------------------------------


def _fields(data: object, allowed: Collection[str], where: str) -> Mapping:
    if not isinstance(data, Mapping):
        raise ContractFormatError(f"{where} tiene que ser un grupo de campos.")
    if unknown := [str(name) for name in data if name not in allowed]:
        raise ContractFormatError(f"Campo desconocido en {where}: {', '.join(unknown)}.")
    return data


def _items(data: object, where: str) -> list:
    if data in (None, ""):
        return []
    if not isinstance(data, list) or len(data) > _MAX_ITEMS:
        raise ContractFormatError(f"{where} tiene que ser una lista de {_MAX_ITEMS} como mucho.")
    return data


def _clean(text: str) -> str:
    """One line without invisible characters. What is not shown must not be agreed."""
    return "".join(c for c in " ".join(text.split()) if c.isprintable())


def _text(data: object, where: str) -> str:
    if data is None:
        return ""
    if not isinstance(data, str) or len(data) > _MAX_TEXT:
        raise ContractFormatError(f"{where} tiene que ser un texto de {_MAX_TEXT} como mucho.")
    return _clean(data)


def _path(path: str) -> str:
    """One spelling per path, or a prohibition could miss the file that it names."""
    folder = "/" if path.endswith(("/", "/.")) and path.strip("./") else ""
    return f"{PurePosixPath(path)}{folder}" if path else ""


def _paths(data: object, where: str) -> tuple[str, ...]:
    paths = (_path(_text(item, where)) for item in _items(data, where))
    return tuple(sorted({path for path in paths if path}))


def _essential(data: object) -> bool:
    value = _YES.get(data.strip().casefold()) if isinstance(data, str) else data
    if not isinstance(value, bool):
        raise ContractFormatError("«esencial» solo admite sí o no.")
    return value


def parse_terms(data: object) -> Terms:
    """Read the closed fields. One unknown field or wrong type discards everything."""
    known = {"version", "resultado", "criterios", "decisiones", "alcance", "dependencias"}
    data = _fields(data, known, "el contrato")
    if data.get("version", VERSION) not in (VERSION, str(VERSION)):
        raise ContractFormatError("Versión de contrato no admitida.")
    criteria = []
    for row in _items(data.get("criterios"), "«criterios»"):
        row = _fields(row, {"id", "texto", "prueba", "objetivo", "esencial"}, "un criterio")
        criteria.append(
            Criterion(
                id=_text(row.get("id"), "«id»"),
                text=_text(row.get("texto"), "«texto»"),
                proof=_text(row.get("prueba"), "«prueba»"),
                target=_text(row.get("objetivo"), "«objetivo»"),
                essential=_essential(row.get("esencial", True)),
            )
        )
    decisions = []
    for row in _items(data.get("decisiones"), "«decisiones»"):
        row = _fields(row, {"pregunta", "respuesta"}, "una decisión")
        decision = Decision(
            _text(row.get("pregunta"), "«pregunta»"), _text(row.get("respuesta"), "«respuesta»")
        )
        if not decision.question:
            raise ContractFormatError("Una decisión no dice qué hay que decidir.")
        decisions.append(decision)
    scope = _fields(data.get("alcance") or {}, {"permitir", "prohibir"}, "«alcance»")
    dependencies = _items(data.get("dependencias"), "«dependencias»")
    return Terms(
        outcome=_text(data.get("resultado"), "«resultado»"),
        criteria=tuple(criteria),
        decisions=tuple(decisions),
        allowed=_paths(scope.get("permitir"), "«permitir»"),
        forbidden=_paths(scope.get("prohibir"), "«prohibir»"),
        dependencies=tuple(filter(None, (_text(d, "«dependencias»") for d in dependencies))),
    )


def dump_terms(terms: Terms) -> dict:
    """The same fields that `parse_terms` reads."""
    return {
        "version": VERSION,
        "resultado": terms.outcome,
        "criterios": [
            {
                "id": c.id, "texto": c.text, "prueba": c.proof, "objetivo": c.target,
                "esencial": c.essential,
            }
            for c in terms.criteria
        ],
        "decisiones": [{"pregunta": d.question, "respuesta": d.answer} for d in terms.decisions],
        "alcance": {"permitir": list(terms.allowed), "prohibir": list(terms.forbidden)},
        "dependencias": list(terms.dependencies),
    }


def without_block(text: str) -> str:
    """The prose of an order. Agents read the frozen terms, not a draft that may differ."""
    return _BLOCK.sub("", text).strip()


def contract_block(text: str) -> str:
    """The `contrato` block as written, to move it along with its text."""
    return "\n".join(match[0].strip() for match in _BLOCK.finditer(text))


def read_block(text: str) -> tuple[Terms | None, str]:
    """Terms of the only `contrato` block of a text, or why they are not used."""
    found = [match[1] for match in _BLOCK.finditer(text)]
    openings = len(_OPENING.findall(text))
    if not openings:
        return None, ""
    if len(found) != 1 or openings != 1:
        return None, "Hay más de un bloque de contrato, o uno sin cerrar. No se usa ninguno."
    if len(found[0]) > _MAX_BLOCK:
        return None, "El bloque de contrato es demasiado largo y no se usa."
    try:
        return parse_terms(yaml.load(found[0], Loader=_BlockLoader)), ""
    except (yaml.YAMLError, ContractFormatError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, ContractFormatError) else "no se puede leer."
        return None, f"El bloque de contrato no se usa: {reason}"


def _planner_declarations(text: str) -> list[tuple[str, FencedBlock | None, str]]:
    blocks, inside = scan_fenced_blocks(text)
    by_start = {block.start: block for block in blocks}
    declarations: list[tuple[str, FencedBlock | None, str]] = []
    canonical_starts: set[int] = set()
    lines = text.splitlines()
    for block in blocks:
        if not _OPENING.match(lines[block.start]):
            continue
        if block.info != "contrato":
            declarations.append(
                (
                    "malformed",
                    None,
                    "La apertura de la declaración de criterios no es válida; no se usa.",
                )
            )
            continue
        problem = (
            "" if block.closed else "La declaración de criterios no tiene cierre de cerca."
        )
        declarations.append(("canonical", block if block.closed else None, problem))
        canonical_starts.add(block.start)
    for index, line in enumerate(lines):
        if inside[index] or not _PLANNER_CONTRACT_HEADING.match(line):
            continue
        next_index = index + 1
        while next_index < len(lines):
            while next_index < len(lines) and not lines[next_index].strip():
                next_index += 1
            block = by_start.get(next_index)
            if block is None:
                break
            if block.start in canonical_starts:
                next_index = block.end
                continue
            if block.info.lower() not in {"yaml", "yml"}:
                break
            problem = (
                "" if block.closed else "La declaración de criterios no tiene cierre de cerca."
            )
            declarations.append(("variant", block if block.closed else None, problem))
            next_index = block.end
    return declarations


def _with_planner_issue(contract: CriteriaContract, issue: str) -> CriteriaContract:
    return replace(
        contract,
        validation_issues=tuple(dict.fromkeys([*contract.validation_issues, issue])),
    )


def _planned_terms(
    kind: str, block: FencedBlock
) -> tuple[Terms, tuple[str, ...], tuple[str, ...]]:
    if len(block.content) > _MAX_BLOCK:
        raise ContractFormatError("La declaración de criterios es demasiado larga y no se usa.")
    data = yaml.load(block.content, Loader=_BlockLoader)
    if kind == "canonical":
        if not isinstance(data, Mapping):
            raise ContractFormatError("el contrato tiene que ser un grupo de campos.")
        contract_data = data
    else:
        if not isinstance(data, Mapping) or set(data) != {"contrato"}:
            raise ContractFormatError("La raíz tiene que ser «contrato».")
        inner = data["contrato"]
        if not isinstance(inner, Mapping):
            raise ContractFormatError("«contrato» tiene que ser un grupo de campos.")
        if "criterios" not in inner:
            raise ContractFormatError("Falta la lista «criterios».")
        contract_data = inner
    terms = parse_terms(contract_data)
    raw_criteria = contract_data.get("criterios")
    if not isinstance(raw_criteria, list) or not raw_criteria:
        return terms, (
            "La declaración de criterios no contiene una lista «criterios» con valor.",
        ), ()
    criteria = []
    issues: list[str] = []
    rejected_ids: list[str] = []
    for row, criterion in zip(raw_criteria, terms.criteria, strict=True):
        raw_id = row.get("id") if isinstance(row, Mapping) else None
        label = f"El criterio {raw_id}" if isinstance(raw_id, str) and raw_id else "Un criterio"
        updates: dict[str, str] = {}
        rejected = False
        for field, attribute in (("prueba", "proof"), ("objetivo", "target")):
            raw_value = row.get(field) if isinstance(row, Mapping) else None
            if not isinstance(raw_value, str):
                continue
            if any(
                not char.isprintable() or (char.isspace() and char != " ")
                for char in raw_value
            ):
                issues.append(
                    f"{label} tiene un «{field}» con tabuladores, saltos de línea o "
                    "espacios no separables; no se usa."
                )
                rejected = True
                break
            updates[attribute] = raw_value
        if rejected:
            if criterion.id:
                rejected_ids.append(criterion.id)
            continue
        criteria.append(replace(criterion, **updates))
    return replace(terms, criteria=tuple(criteria)), tuple(issues), tuple(rejected_ids)


def _criteria_from_planned_terms(
    terms: Terms,
    *,
    source_stage: str,
    available_invariants: Collection[str] | None,
    reserved_ids: Collection[str],
) -> tuple[tuple[AcceptanceCriterion, ...], tuple[str, ...]]:
    issues: list[str] = []
    explicit_ids = {row.id for row in terms.criteria if row.id}
    used_ids = set(explicit_ids) | set(reserved_ids)
    seen_explicit: set[str] = set()
    auto_seq = 1
    criteria: list[AcceptanceCriterion] = []
    for row in terms.criteria:
        if row.id:
            criterion_id = row.id
            if criterion_id in seen_explicit:
                issues.append(f"El identificador {criterion_id} está repetido.")
                continue
            seen_explicit.add(criterion_id)
            if not _CRITERION_ID.fullmatch(criterion_id):
                issues.append(f"Al criterio «{criterion_id}» le falta un identificador o el texto.")
                continue
        else:
            while f"CA-{auto_seq}" in used_ids:
                auto_seq += 1
            criterion_id = f"CA-{auto_seq}"
            auto_seq += 1
            used_ids.add(criterion_id)
        if not row.text:
            issues.append(f"Al criterio «{criterion_id}» le falta un identificador o el texto.")
            continue
        criterion, row_issues = criterion_from_fields(
            crit_id=criterion_id,
            criterion_text=row.text,
            raw_vehicle=row.proof,
            raw_target=row.target,
            raw_essential="sí" if row.essential else "no",
            source_stage=source_stage,
            available_invariants=available_invariants,
            literal_fields=True,
        )
        issues.extend(row_issues)
        if criterion is not None:
            if not row.id:
                criterion = replace(criterion, auto_id=True)
            criteria.append(criterion)
    return tuple(criteria), tuple(dict.fromkeys(issues))


def parse_planned_criteria(
    text: str,
    *,
    source_stage: str = "",
    available_invariants: Collection[str] | None = None,
    reserved_ids: Collection[str] = (),
) -> CriteriaContract:
    """Read criteria declared by the planner without weakening Markdown or launch terms."""
    markdown, markdown_declared_ids = _parse_criteria_markdown_details(
        text,
        source_stage=source_stage,
        available_invariants=available_invariants,
    )
    declarations = _planner_declarations(text)
    if not declarations:
        return markdown
    if len(declarations) > 1:
        return _with_planner_issue(
            markdown,
            "Hay más de una declaración de criterios en la salida; no se usa ninguna.",
        )
    kind, block, problem = declarations[0]
    if problem or block is None:
        return _with_planner_issue(markdown, problem or "La declaración de criterios no se usa.")
    try:
        terms, declaration_issues, rejected_ids = _planned_terms(kind, block)
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, ContractFormatError) else "no se puede leer."
        return _with_planner_issue(
            markdown,
            f"La declaración de criterios no se usa: {reason}",
        )
    reserved = (
        set(reserved_ids)
        | {criterion.id for criterion in markdown.criteria}
        | set(markdown_declared_ids)
        | set(rejected_ids)
    )
    criteria, issues = _criteria_from_planned_terms(
        terms,
        source_stage=source_stage,
        available_invariants=available_invariants,
        reserved_ids=reserved,
    )
    issues = tuple(dict.fromkeys([*declaration_issues, *issues]))
    pending = finalize_pending_coverage(
        criteria,
        extract_pending_coverage_section(text, include_prose=True),
    )
    structured = CriteriaContract(
        criteria=criteria,
        pending_coverage=pending,
        validation_issues=issues,
        source_stage=source_stage,
    )
    if not structured.has_content:
        return markdown
    return merge_criteria_contracts(markdown, structured, same_stage=True)


def _terms_of(text: str) -> tuple[Terms, str]:
    """Draft of a text. Criteria written for older versions are worth keeping as a draft."""
    terms, note = read_block(text)
    if terms is not None or note:
        return terms or Terms(), note
    return Terms(
        criteria=tuple(
            Criterion(
                c.id, _clean(c.criterion), _clean(c.vehicle_raw), _clean(c.target), c.essential
            )
            for c in parse_criteria_markdown(text).criteria
        )
    ), ""


def _combine(own: Terms, proposed: Terms) -> tuple[Terms, tuple[str, ...]]:
    """Discovery refines the item. It cannot silently drop what restricts the task."""
    asked = {d.question for d in proposed.decisions}
    kept = tuple(d for d in own.decisions if not d.answer and d.question not in asked)
    terms = replace(
        proposed,
        forbidden=tuple(sorted({*own.forbidden, *proposed.forbidden})),
        decisions=(*proposed.decisions, *kept),
    )
    notes = []
    if own.allowed:
        added = [path for path in proposed.allowed if not _within(path, own.allowed)]
        if added:
            notes.append(f"Discovery amplía el alcance de la ficha: {', '.join(added)}.")
    answers = {d.question: d.answer for d in proposed.decisions}
    notes.extend(
        f"Discovery da por respondido «{question}»: {answers[question]}"
        for question in own.open_questions
        if answers.get(question)
    )
    now = {c.id: c for c in proposed.criteria}
    changed = [c.id for c in own.criteria if c.essential and now.get(c.id) != c]
    if changed:
        notes.append(f"Discovery cambia o quita criterios de la ficha: {', '.join(changed)}.")
    return terms, tuple(notes)


# Draft and agreement ----------------------------------------------------------------------------


def order_text(item: BacklogItemRecord) -> str:
    return f"{item.summary.strip()}\n\n{item.details_md.strip()}".strip()


def source_revision(
    brief: str | None, item: BacklogItemRecord | None, session: DiscoverySessionRecord | None
) -> str:
    """Fingerprint of what a draft comes from.

    The earlier task of the item counts, so a confirmation cannot launch it again once cancelled.
    """
    body: list = [[content_rev(item), item.task_id] if item else None]
    if session is not None:
        body += [session.session_id, session.latest_brief, len(session.turns)]
    elif item is None:
        body.append(brief)
    return hashlib.sha256(json.dumps(body).encode()).hexdigest()


def draft_contract(
    title: str,
    brief: str | None,
    config: FactoryConfig,
    *,
    item: BacklogItemRecord | None = None,
    session: DiscoverySessionRecord | None = None,
    from_issue: bool = False,
) -> TaskContract:
    """Contract that an order would freeze now. Nobody has confirmed it."""
    text = brief or ""
    if item is not None:
        text = order_text(item)
    elif session is not None:
        text = session.initial_idea
    terms, note = _terms_of(text)
    notes = [note]
    prose = [text]
    if session is not None:
        prose.append(session.latest_brief or "")
        proposed, note = read_block(session.latest_brief or "")
        notes.append(note)
        if proposed is not None:
            terms, changes = _combine(terms, proposed)
            notes.extend(changes)
        elif not note:
            notes.append("Discovery todavía no ha preparado el contrato.")
    # A hint for the person. It neither blocks nor grants.
    hints = [
        line.strip()
        for part in prose
        for line in without_block(part).splitlines()
        if _MAYBE_OPEN.search(line)
    ]
    notes.extend(f"El texto parece tener algo por decidir: «{line[:200]}»" for line in hints[:3])
    found = _KEY.search(text)
    key = (item.source_key or item.item_id) if item is not None else found[1] if found else ""
    return TaskContract(
        source=(
            "issue" if from_issue
            else "discovery" if session is not None
            else "item" if item is not None
            else "brief"
        ),
        key=key,
        title=title.strip(),
        terms=terms,
        max_calls=config.budget.max_order_calls,
        order=text.strip(),
        publish=config.delivery.enabled,
        base_branch=config.delivery.base_branch or "",
        automatic_merge=config.risk_policy.auto_merge_low_risk,
        notes=tuple(dict.fromkeys(filter(None, notes))),
        origin=(item.origin_key or "") if item is not None else "",
    )


def _changes(own: Terms, proposed: Terms) -> list[str]:
    """What a conversation removes from an item or says in another way. Adding is not a change."""
    changed = [c.id for c in own.criteria if c not in proposed.criteria]
    changed += [f"«{d.question}»" for d in own.decisions if d not in proposed.decisions]
    if own.allowed and own.allowed != proposed.allowed:
        changed.append("qué se puede cambiar")
    changed += [f"la prohibición de {p}" for p in own.forbidden if p not in proposed.forbidden]
    changed += [f"la dependencia {d}" for d in own.dependencies if d not in proposed.dependencies]
    return changed


def _whole_order(item: BacklogItemRecord, session: DiscoverySessionRecord) -> Terms:
    """The order to divide. If the item and its conversation disagree, a person decides first.

    The item is archived afterwards, so nobody could compare the parts with it when launching.
    """
    own, unreadable = _terms_of(order_text(item))
    proposed, note = read_block(session.latest_brief or "")
    if unreadable or note:
        raise ValueError(f"No se puede dividir. {unreadable or note}")
    if proposed is None:
        return own
    if changed := _changes(own, proposed):
        remedy = (
            "Pulsa «Guardar en Backlog» para sustituir la ficha por lo conversado"
            if session.backlog_item_id == item.item_id
            else "Corrige la ficha de destino"
        )
        raise ValueError(
            f"La conversación cambia o quita algo de la ficha: {', '.join(changed)}. "
            f"{remedy}, o pide a Discovery que lo mantenga, y divide otra vez."
        )
    return proposed


def divide(
    item: BacklogItemRecord,
    session: DiscoverySessionRecord,
    parts: Sequence[BacklogSplitProposal],
) -> tuple[str, ...]:
    """Text of each part of an order. The agent chooses who keeps what. The factory copies it.

    Every part inherits prohibitions, decisions and dependencies, and is born unconfirmed.
    """
    terms = _whole_order(item, session)
    if terms == Terms():
        return tuple(part.details_md for part in parts)
    known = {c.id: c for c in terms.criteria}
    if len(known) != len(terms.criteria):
        raise ValueError("Hay criterios con el identificador repetido. Corrígelos antes.")
    kept = {name for part in parts for name in part.criteria}
    lost = [c for c in terms.criteria if c.id not in kept]
    if essential := [c.id for c in lost if c.essential]:
        names = ", ".join(essential)
        raise ValueError(f"La división deja criterios esenciales sin parte: {names}.")
    names = ", ".join(c.id for c in lost)
    remark = f"\n\n> Ninguna parte conserva estos criterios opcionales: {names}." if lost else ""
    texts = []
    for part in parts:
        if unknown := [name for name in part.criteria if name not in known]:
            raise ValueError(f"«{part.title}» cita criterios que no existen: {', '.join(unknown)}.")
        allowed = _paths(list(part.allowed), "«permitir»") or terms.allowed
        # An invalid path inherited from the order stays as a gap of the part.
        wider = [
            path
            for path in allowed
            if terms.allowed  # Without a scope to exceed, any part narrows it.
            and path not in terms.allowed
            and (_path_problem(path) or not _within(path, terms.allowed))
        ]
        if wider:
            raise ValueError(f"«{part.title}» amplía el alcance del encargo: {', '.join(wider)}.")
        own = replace(
            terms,
            outcome=_text(part.summary, "«resumen»") or part.title,
            criteria=tuple(known[name] for name in dict.fromkeys(part.criteria)),
            allowed=allowed,
        )
        body = yaml.safe_dump(dump_terms(own), allow_unicode=True, sort_keys=False, width=10**6)
        text = f"{without_block(part.details_md)}{remark}\n\n```contrato\n{body}```".strip()
        copied, problem = read_block(text)
        if copied != own:
            raise ValueError(f"«{part.title}» perdería su contrato. {problem}".strip())
        texts.append(text)
    return tuple(texts)


def _path_problem(path: str) -> str:
    if path.startswith(("/", "~")) or ".." in PurePosixPath(path).parts or "\\" in path:
        return "tiene que ser relativa al proyecto"
    if any(mark in path for mark in "*?") or path.strip("./") == "":
        return "tiene que ser un archivo o una carpeta concretos"
    return ""


def _readable(proof: str) -> bool:
    try:
        parse_verification_vehicle(proof)
    except CriteriaContractError:
        return False
    return True


def find_gaps(terms: Terms, invariants: Collection[str] = ()) -> tuple[str, ...]:
    """What prevents a person from confirming these terms, in their words."""
    gaps = list(find_errors(terms, invariants))
    if not terms.outcome:
        gaps.append("Falta el resultado esperado.")
    if not any(c.essential for c in terms.criteria):
        gaps.append("Falta al menos un criterio esencial.")
    gaps.extend(f"Falta decir cómo se comprueba {c.id}." for c in terms.criteria if not c.proof)
    gaps.extend(f"Falta decidir: {question}" for question in terms.open_questions)
    if not terms.allowed:
        gaps.append("Falta decir qué partes del proyecto se pueden cambiar.")
    return tuple(dict.fromkeys(gaps))


def find_errors(terms: Terms, invariants: Collection[str] = ()) -> tuple[str, ...]:
    """Terms that say something unusable. What is only missing is not an error."""
    errors = []
    ids = [c.id for c in terms.criteria]
    for criterion in terms.criteria:
        name = criterion.id or criterion.text or "sin nombre"
        if not _CRITERION_ID.fullmatch(criterion.id) or not criterion.text:
            errors.append(f"Al criterio «{name}» le falta un identificador o el texto.")
        elif ids.count(criterion.id) > 1:
            errors.append(f"El identificador {name} está repetido.")
        elif criterion.proof:
            try:
                kind, _, _ = parse_verification_vehicle(
                    criterion.proof, available_invariants=invariants
                )
            except CriteriaContractError:
                errors.append(f"No se reconoce cómo se comprueba {name}.")
            else:
                if kind is VerificationVehicleKind.VISUAL_CHECK:
                    problem = visual_capture_problem(criterion.target)
                    if problem:
                        errors.append(f"{name}: {problem}")
    for path in (*terms.allowed, *terms.forbidden):
        if problem := _path_problem(path):
            errors.append(f"La ruta «{path}» {problem}.")
    for path in terms.allowed:
        if _within(path, terms.forbidden):
            errors.append(f"«{path}» está permitida y prohibida a la vez.")
    return tuple(dict.fromkeys(errors))


def seal(
    draft: TaskContract,
    agreement: Agreement,
    source_rev: str,
    *,
    at: str,
    invariants: Collection[str] = (),
) -> TaskContract:
    """Freeze what a person saw. Any difference with the current draft launches nothing."""
    contract = replace(draft, terms=parse_terms(agreement.terms), shown=True)
    if agreement.source_rev != source_rev or agreement.digest != contract.digest:
        raise ContractConflictError(
            "El encargo ha cambiado desde que lo abriste. Revísalo de nuevo antes de lanzar."
        )
    if not agreement.confirm:
        return contract
    channel = agreement.by.partition(":")[0]
    if (
        contract.source == "issue"
        or channel not in CONFIRMING_CHANNELS
        or not is_valid_human_actor(agreement.by)
    ):
        raise ContractConflictError("Este canal no puede confirmar un contrato.")
    if gaps := find_gaps(contract.terms, invariants):
        raise ContractIncompleteError(" ".join(gaps))
    return replace(
        contract, confirmation=Confirmation(agreement.by, at, contract.digest, source_rev)
    )


def same_terms(contract: TaskContract, agreement: Agreement) -> bool:
    """The digest has to belong to the terms that come with it, not only to the frozen ones."""
    sent = replace(contract, terms=parse_terms(agreement.terms))
    return contract.digest == agreement.digest == sent.digest


def repeats(raw: str | None, agreement: Agreement) -> bool:
    """The task that is already queued comes from this same confirmation."""
    contract = load_contract(raw)
    return (
        agreement.confirm
        and contract is not None
        and contract.confirmed
        and contract.confirmation.source_rev == agreement.source_rev
        and same_terms(contract, agreement)
    )


def within_agreement(config: FactoryConfig, contract: TaskContract | None) -> FactoryConfig:
    """Later settings can narrow what a person saw when launching, never widen it.

    More calls need an explicit grant, which the ledger adds on top of this limit.
    """
    if contract is None or not contract.shown:
        return config
    limits = (contract.max_calls, config.budget.max_order_calls)
    return replace(
        config,
        budget=replace(config.budget, max_order_calls=min(filter(None, limits), default=0)),
        delivery=replace(
            config.delivery,
            enabled=config.delivery.enabled and contract.publish,
            base_branch=contract.base_branch or None,
        ),
        risk_policy=replace(
            config.risk_policy,
            auto_merge_low_risk=(
                config.risk_policy.auto_merge_low_risk and contract.automatic_merge
            ),
        ),
    )


def serialize_contract(contract: TaskContract) -> str:
    return json.dumps({**asdict(contract), "terms": dump_terms(contract.terms)}, ensure_ascii=False)


def load_contract(raw: str | None) -> TaskContract | None:
    """Tasks from earlier versions have none. An unreadable one grants nothing either."""
    try:
        data = json.loads(raw or "")
        if data["version"] != VERSION:
            return None
        confirmation = data.pop("confirmation")
        return TaskContract(
            **{
                **data,
                "terms": parse_terms(data["terms"]),
                "notes": tuple(data["notes"]),
                "confirmation": Confirmation(**confirmation) if confirmation else None,
            }
        )
    except (KeyError, TypeError, ValueError):
        return None


# Effective contract -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Amendment:
    """Something a person added after the launch. Today only the answer to open decisions."""

    kind: str
    question: str
    answer: str


@dataclass(frozen=True, slots=True)
class EffectiveContract:
    """The frozen order plus its amendments. The only reading that later stages use."""

    original: TaskContract
    amendments: tuple[Amendment, ...] = ()

    @property
    def revision(self) -> str:
        """Changes with every amendment, so that earlier evidence stops being valid."""
        if not self.amendments:
            return self.original.digest
        body = json.dumps([self.original.digest, *map(asdict, self.amendments)])
        return hashlib.sha256(body.encode()).hexdigest()

    @property
    def confirmed(self) -> bool:
        return self.original.confirmed

    @property
    def terms(self) -> Terms:
        return self.original.terms

    @property
    def awaiting(self) -> tuple[str, ...]:
        """Questions of the order that nobody has answered yet."""
        answered = any(amendment.kind == ANSWER for amendment in self.amendments)
        return () if answered else self.terms.open_questions

    @property
    def criteria(self) -> tuple[AcceptanceCriterion, ...]:
        """Agreed criteria. Without a readable proof, a person has to look."""
        found = []
        for item in self.terms.criteria:
            if not item.text:
                continue
            try:
                kind, raw, invariant = parse_verification_vehicle(item.proof)
            except CriteriaContractError:
                kind = VerificationVehicleKind.MANUAL_ONLY
                raw, invariant = kind.value, None
            found.append(
                AcceptanceCriterion(
                    item.id, item.text, kind, raw, invariant, item.target, item.essential,
                    source_stage="contract",
                )
            )
        return tuple(found)


def effective_contract(
    raw: str | None, steps: Sequence[StepRunRecord] = ()
) -> EffectiveContract | None:
    contract = load_contract(raw)
    if contract is None:
        return None
    # A question and its immediate reply. A later approval answers something else.
    answers = tuple(
        Amendment(ANSWER, asked.summary or "", reply.summary or "")
        for asked, reply in zip(steps, steps[1:], strict=False)
        if asked.runner == RUNNER
        and asked.status == ASKED
        and reply.runner == "human_governance"
        and reply.status in _ANSWERS
    )
    return EffectiveContract(contract, answers)


def _visual_restore_issue(criterion: AcceptanceCriterion) -> str:
    return (
        f"{criterion.id}: el plan no conserva el criterio visual esencial acordado; "
        "se restaura el compromiso."
    )


def protect_criteria(
    contract: EffectiveContract | None, planned: CriteriaContract
) -> tuple[CriteriaContract, tuple[str, ...]]:
    """A plan may choose how to test an essential criterion, not weaken or drop it."""
    kinds = VerificationVehicleKind
    tests = {kinds.EXISTING_TEST, kinds.NEW_SEAM_TEST, kinds.INVARIANT}
    agreed = {c.id: c for c in contract.criteria if c.essential} if contract else {}
    agreed_original = dict(agreed)
    auto_matches: set[str] = set()
    for criterion in planned.criteria:
        if not criterion.auto_id:
            continue
        for frozen_id, frozen in agreed_original.items():
            if _same_criterion_content(frozen, criterion):
                auto_matches.add(frozen_id)
                if frozen_id in agreed:
                    agreed[frozen_id] = _with_literal_target_required(
                        agreed[frozen_id], criterion
                    )
                break
    restored, result = [], []
    issues = list(planned.validation_issues)
    for criterion in planned.criteria:
        if criterion.auto_id and any(
            _same_criterion_content(frozen, criterion) for frozen in agreed_original.values()
        ):
            continue
        frozen = agreed.get(criterion.id)
        if frozen is not None:
            if criterion.id in auto_matches and not _same_criterion_content(frozen, criterion):
                issues.append(
                    f"{criterion.id}: la planificación incluye un criterio distinto con ese "
                    "identificador junto al criterio sin identificador; se conserva el anterior."
                )
                agreed[criterion.id] = _with_literal_target_required(frozen, criterion)
                continue
            agreed.pop(criterion.id)
            frozen_is_visual = frozen.vehicle_kind is kinds.VISUAL_CHECK
            frozen_views = (
                visual_capture_slugs(frozen.target) if frozen_is_visual else ()
            )
            planned_views = (
                visual_capture_slugs(criterion.target)
                if criterion.vehicle_kind is kinds.VISUAL_CHECK
                else ()
            )
            visual_weakened = frozen_is_visual and (
                criterion.vehicle_kind is not kinds.VISUAL_CHECK
                or (
                    bool(frozen_views)
                    and not set(frozen_views).issubset(set(planned_views))
                )
            )
            weaker = (
                criterion.vehicle_kind is kinds.MANUAL_ONLY
                or (frozen.vehicle_kind in tests and criterion.vehicle_kind not in tests)
                or (
                    frozen.vehicle_kind is kinds.INVARIANT
                    and criterion.invariant_id != frozen.invariant_id
                )
                or visual_weakened
            )
            kept = frozen if weaker else replace(
                criterion, criterion=frozen.criterion, essential=True
            )
            kept = _with_literal_target_required(kept, frozen, criterion)
            needs_restore = (
                (weaker and criterion.vehicle_kind is not frozen.vehicle_kind)
                or (weaker and criterion.invariant_id != frozen.invariant_id)
                or visual_weakened
                or not criterion.essential
                or " ".join(criterion.criterion.split()) != " ".join(frozen.criterion.split())
            )
            if needs_restore:
                restored.append(criterion.id)
                if frozen_is_visual:
                    issues.append(_visual_restore_issue(frozen))
            criterion = kept
        result.append(criterion)
    for frozen in agreed.values():
        if frozen.vehicle_kind is kinds.VISUAL_CHECK and frozen.id not in auto_matches:
            issues.append(_visual_restore_issue(frozen))
    restored.extend(agreed)
    result.extend(agreed.values())
    return replace(
        planned,
        criteria=tuple(result),
        validation_issues=tuple(dict.fromkeys(issues)),
    ), tuple(sorted(restored))


def _within(path: str, surfaces: Sequence[str]) -> bool:
    return any(path == s.rstrip("/") or path.startswith(s.rstrip("/") + "/") for s in surfaces)


def _is_process_document(path: str) -> bool:
    """Notes that the workflow itself writes. Protected surfaces are never part of them."""
    return (
        path.endswith(".md") and _within(path, _PROCESS) and match_protected_surface(path) is None
    )


def contract_rules(
    contract: EffectiveContract | None,
    changed: Sequence[str],
    *,
    autonomous: bool,
    evidence_revision: str | None = None,
) -> tuple[str, ...]:
    """Reasons to ask a person before delivering. What is forbidden prevails over the rest."""
    rules = []
    terms = contract.terms if contract is not None else Terms()
    for path in sorted(set(changed)):
        if _within(path, terms.forbidden):
            rules.append(f"contract:forbidden:{path}")
        elif (
            terms.allowed and not _within(path, terms.allowed) and not _is_process_document(path)
        ):
            rules.append(f"contract:outside-scope:{path}")
    if contract is not None and evidence_revision not in (None, contract.revision):
        rules.append(STALE)
    if autonomous and (contract is None or not contract.confirmed):
        rules.append(ASSISTED)
    return tuple(rules)


def format_contract(contract: EffectiveContract | None) -> str:
    """Tell agents what is fixed. Plain orders without terms add nothing."""
    if contract is None or contract.terms == Terms():
        return ""
    terms = contract.terms
    title = (
        "Frozen order contract (confirmed by the operator, you cannot change it):"
        if contract.confirmed
        else "Order terms at launch (not confirmed, they restrict you but grant nothing):"
    )
    lines = [title]
    for label, values in (
        ("Expected outcome", (terms.outcome,)),
        ("Essential criteria", (f"{c.id}: {c.text}" for c in terms.criteria if c.essential)),
        ("Decisions taken", (f"{d.question} -> {d.answer}" for d in terms.decisions if d.answer)),
        ("Allowed scope", terms.allowed),
        ("Forbidden, even inside the allowed scope", terms.forbidden),
        ("Depends on", terms.dependencies),
        ("Delivery target", (contract.original.delivery,)),
    ):
        values = tuple(filter(None, values))
        if values:
            lines.append(f"- {label}: {'; '.join(values)}")
    if terms.open_questions:
        lines.append(f"- Left open at launch: {'; '.join(terms.open_questions)}")
    for amendment in contract.amendments:
        lines.append(f"- Asked to the operator: {amendment.question}")
        lines.append(f"- Operator answer to what was open: {amendment.answer}")
    if contract.awaiting:
        lines.append(
            "- The factory asks the operator about what is open before the build. Plan around "
            "it and do not raise it again with NEEDS_HUMAN_DECISION."
        )
    others = " and other files are not authorized" if terms.allowed else ""
    lines.append(
        "It prevails over any later spec or plan. Essential criteria cannot be dropped, reworded "
        f"or made optional{',' if others else ''}{others}. If the order cannot be met "
        "within it, say so explicitly instead of widening it."
    )
    return "\n".join(lines)


def format_missing_terms(contract: EffectiveContract | None) -> str:
    """Ask the planner to settle what the person left out, instead of asking the person."""
    if contract is None or contract.confirmed:
        return ""
    terms = contract.terms
    missing = [
        text
        for absent, text in (
            (not terms.outcome, "the expected outcome"),
            (not any(c.essential for c in terms.criteria), "the essential criteria"),
            (
                not terms.criteria or any(not _readable(c.proof) for c in terms.criteria),
                "how each criterion is verified (manual-only may just mean nobody chose)",
            ),
            (not terms.allowed, "the files or folders that need to change"),
        )
        if absent
    ]
    if not missing:
        return ""
    return (
        f"The operator launched without settling: {'; '.join(missing)}. Settle it yourself from "
        "the order and the code, keep it as small as the order allows, and write it in the spec. "
        "Whatever the operator did write still binds you. Never ask about paths, kinds of test "
        "or technical choices. Use NEEDS_HUMAN_DECISION only for a product decision that changes "
        "the result and that neither the order nor the code answers."
    )


def format_open_decisions(contract: EffectiveContract) -> str:
    return "Falta decidir antes de implementar:\n" + "\n".join(
        f"- {question}" for question in contract.awaiting
    )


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
