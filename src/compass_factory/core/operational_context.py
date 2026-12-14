"""Pure domain engine for selective on-demand operational context resolution."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Protocol

from compass_factory.core.models import (
    OperationalContextBundle,
    OperationalContextConfig,
    OperationalContextReceipt,
    OperationalFact,
    OperationalFactLevel,
    OperationalFreshness,
    OperationalIssue,
    OperationalIssueKind,
    OperationalOmission,
    OperationalProbeConfig,
    OperationalProbeResult,
    OperationalSheetRef,
    ProjectOperationalConfig,
)


class _ProbeRunnerLike(Protocol):
    def run_probe(
        self, probe: OperationalProbeConfig, *, max_timeout_sec: int | None = None
    ) -> OperationalProbeResult: ...


_TRACE_START = "---OPERATIONAL_CONTEXT_TRACE---"
_TRACE_END = "---END_OPERATIONAL_CONTEXT_TRACE---"

_CODE_FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_KEY_VALUE_LINE_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:`([^`]+)`|\*{1,2}([^*]+?)\*{1,2}"
    r"|([A-Za-z0-9_.\- áéíóúÁÉÍÓÚñÑ]+?))\s*:\s*(.+)$"
)
_INNER_KV_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_.-]{1,40})\s*(?:=|:)\s*(.+)$")
_ENV_TAG_RE = re.compile(r"\[env:([A-Za-z0-9._-]+)\]", re.IGNORECASE)
_OPS_TAG_RE = re.compile(r"\[ops:([A-Za-z0-9._-]+)\]", re.IGNORECASE)
_TTL_RE = re.compile(r"^\s*(\d+)\s*([mhdw])\s*$", re.IGNORECASE)
_QUOTED_COPY_RE = re.compile(r"«[^»]*»|\"[^\"]*\"|'[^']*'|`[^`]*`")

_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|"
    r"AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
_BEARER_VALUE_RE = re.compile(
    r"(?i)(\bBearer\s+)(?!<|\$\{|\$\(|env:|secret:|vault:|placeholder|"
    r"example|ejemplo|none|n/a|pendiente|\*|\[REDACTED)([A-Za-z0-9._~+/=-]{6,})"
)
_CREDENTIAL_ASSIGN_RE = re.compile(
    r"(?im)(\b(?:password|passwd|api_key|apikey|token|secret)\b\s*[:=]\s*[\"']?)"
    r"(?!<|\$\{|\$\(|env:|secret:|vault:|placeholder|example|ejemplo|none|n/a|pendiente|\*|\[REDACTED)"
    r"([^\s\"'`]{6,})"
)
_PRIVATE_HOME_PATH_RE = re.compile(
    r"(?:/home/[A-Za-z0-9._-]+(?:/[^\s\"'`)\]]*)?|/Users/[A-Za-z0-9._-]+(?:/[^\s\"'`)\]]*)?|"
    r"C:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s\"'`)\]]*)?)"
)

_WILDCARD_ENVS = frozenset({"all", "*", "todos", "any"})

_STRONG_OPS_TOKENS: frozenset[str] = frozenset(
    {
        "ansible",
        "backup",
        "backups",
        "bind",
        "caddy",
        "certificado",
        "cicd",
        "ci/cd",
        "contenedor",
        "contenedores",
        "container",
        "curl",
        "daemon",
        "deploy",
        "desplegar",
        "despliegue",
        "dns",
        "docker",
        "endpoint",
        "entorno",
        "firewall",
        "infra",
        "infraestructura",
        "k8s",
        "kubernetes",
        "loopback",
        "migracion",
        "nginx",
        "operacion",
        "operativo",
        "port",
        "postgres",
        "produccion",
        "production",
        "promocion",
        "proxy",
        "puerto",
        "puertos",
        "release",
        "rollback",
        "servidor",
        "server",
        "socket",
        "ssh",
        "ssl",
        "staging",
        "systemd",
        "tls",
        "topologia",
        "url",
        "vps",
    }
)
_UI_SIGNAL_TOKENS: frozenset[str] = frozenset(
    {
        "badge",
        "boton",
        "cabecera",
        "color",
        "componente",
        "componentes",
        "contraste",
        "css",
        "design",
        "diseno",
        "estilo",
        "estilos",
        "etiqueta",
        "etiquetas",
        "font",
        "frontend",
        "header",
        "icono",
        "iconos",
        "interfaz",
        "layout",
        "modal",
        "movil",
        "pantalla",
        "playwright",
        "pwa",
        "responsive",
        "sheet",
        "sidebar",
        "spacing",
        "tailwind",
        "texto",
        "tipografia",
        "token",
        "tokens",
        "tsx",
        "ui",
        "vista",
    }
)
_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "al",
        "and",
        "con",
        "de",
        "del",
        "el",
        "en",
        "for",
        "la",
        "las",
        "los",
        "o",
        "para",
        "por",
        "sin",
        "the",
        "to",
        "un",
        "una",
        "y",
    }
)
_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "yyyy-mm-dd",
    "pendiente",
    "pending",
    "(indicar",
    "p. ej.",
    "uso ilustrativo",
    "configuracion esperada para",
    "n/a",
    "tbd",
)


@dataclass(frozen=True, slots=True)
class OperationalSheetDocument:
    """Parsed contents of a single docs/brain/operations/<sheet>.md file."""

    relative_path: str
    topic: str
    applicable_tasks: tuple[str, ...]
    environment: str
    authorized_source: str | None
    logical_refs: tuple[str, ...]
    example_facts: tuple[OperationalFact, ...]
    declared_facts: tuple[OperationalFact, ...]
    observed_facts: tuple[OperationalFact, ...]
    missing_declared_keys: tuple[str, ...] = ()
    missing_declared_placeholder: bool = False
    missing_observed_placeholder: bool = False


@dataclass(frozen=True, slots=True)
class OperationalTraceSnapshot:
    """Compact Discovery snapshot carried inside context_brief for delta checks."""

    environment: str | None
    selected_sheets: tuple[str, ...]
    fingerprint: str
    valid_until_by_key: dict[str, str]
    issue_signatures: tuple[str, ...]
    resolved_at: str


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _normalize_token(text: str) -> str:
    return _strip_accents(text).strip().lower()


def _tokenize(text: str) -> set[str]:
    norm = _normalize_token(text)
    raw_tokens = re.findall(r"[a-z0-9][a-z0-9._/-]*", norm)
    tokens: set[str] = set()
    for tok in raw_tokens:
        if tok not in _STOPWORDS:
            tokens.add(tok)
        for sub in re.split(r"[-_/.]", tok):
            if sub and sub not in _STOPWORDS:
                tokens.add(sub)
    return tokens


def sanitize_operational_text(text: str) -> tuple[str, tuple[str, ...]]:
    """Redact private keys, recognizable tokens, literal credentials, and user home paths."""
    if not text:
        return "", ()

    reasons: list[str] = []
    out = text

    out, n_pk = _PRIVATE_KEY_BLOCK_RE.subn("[REDACTED_PRIVATE_KEY]", out)
    out, n_pkh = _PRIVATE_KEY_HEADER_RE.subn("[REDACTED_PRIVATE_KEY]", out)
    if n_pk or n_pkh:
        reasons.append("private_key")

    out, n_tok = _KNOWN_TOKEN_RE.subn("[REDACTED_TOKEN]", out)
    if n_tok:
        reasons.append("service_token")

    out, n_bearer = _BEARER_VALUE_RE.subn(r"\1[REDACTED_CREDENTIAL]", out)
    out, n_cred = _CREDENTIAL_ASSIGN_RE.subn(r"\1[REDACTED_CREDENTIAL]", out)
    if n_bearer or n_cred:
        reasons.append("literal_credential")

    out, n_home = _PRIVATE_HOME_PATH_RE.subn("[REDACTED_PRIVATE_PATH]", out)
    if n_home:
        reasons.append("private_home_path")

    return out, tuple(reasons)


def parse_ttl_duration(raw_ttl: str | None) -> timedelta | None:
    """Parse a compact TTL specification such as 30m, 24h, 7d, or 2w."""
    if not raw_ttl:
        return None
    cleaned = raw_ttl.strip().strip("`*")
    match = _TTL_RE.match(cleaned)
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if amount <= 0:
        return None
    unit_map = {
        "m": timedelta(minutes=amount),
        "h": timedelta(hours=amount),
        "d": timedelta(days=amount),
        "w": timedelta(weeks=amount),
    }
    return unit_map.get(unit)


def _parse_utc_timestamp(raw_value: str | None) -> datetime | None:
    if not raw_value:
        return None
    cleaned = raw_value.strip().strip("`*")
    if not cleaned or _is_placeholder(cleaned):
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        try:
            return datetime.fromisoformat(f"{cleaned}T00:00:00+00:00")
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _is_placeholder(raw_value: str) -> bool:
    cleaned = _normalize_token(raw_value).strip(" \t\r\n*`_:()[]")
    if not cleaned:
        return True
    if cleaned.startswith("<") and cleaned.endswith(">"):
        return True
    return any(marker in cleaned for marker in _PLACEHOLDER_MARKERS)


def _iter_non_fenced_lines(content: str) -> list[str]:
    result: list[str] = []
    active_fence: tuple[str, int] | None = None
    for line in content.splitlines():
        if active_fence is not None:
            fence_char, fence_len = active_fence
            if re.match(rf"^\s*{re.escape(fence_char)}{{{fence_len},}}\s*$", line):
                active_fence = None
            continue
        match = _CODE_FENCE_OPEN_RE.match(line)
        if match:
            fence = match.group(1)
            info = match.group(2)
            if not (fence[0] == "`" and "`" in info):
                active_fence = (fence[0], len(fence))
                continue
        result.append(line)
    return result


def parse_operations_index(content: str) -> tuple[OperationalSheetRef, ...]:
    """Parse docs/brain/operations/index.md table entries ignoring code fences and examples."""
    refs: list[OperationalSheetRef] = []
    for line in _iter_non_fenced_lines(content):
        stripped = line.strip()
        if not stripped.startswith("|") or stripped.count("|") < 4:
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 4:
            continue
        if all(re.fullmatch(r":?-+:?", cell.replace(" ", "")) for cell in cells[:4]):
            continue
        if _normalize_token(cells[0]) in {"tema", "topic"}:
            continue
        if "<tema>" in cells[3].lower() or "<topic>" in cells[3].lower():
            continue
        if cells[0].startswith("*(") and cells[0].endswith(")*"):
            continue

        topic = cells[0].strip("`*_ ")
        applicable = tuple(
            item.strip("`*_ ")
            for item in re.split(r"[,;]", cells[1])
            if item.strip("`*_ ")
        )
        environment = cells[2].strip("`*_ ") or "all"
        raw_sheet = cells[3].strip()
        link_match = _MD_LINK_RE.search(raw_sheet)
        rel_path = link_match.group(1).strip() if link_match else raw_sheet.strip("`*_ <>")
        rel_path = rel_path.split("#", 1)[0].split("?", 1)[0].strip()
        if not topic or not rel_path:
            continue
        refs.append(
            OperationalSheetRef(
                topic=topic,
                applicable_tasks=applicable,
                environment=environment,
                relative_path=rel_path,
            )
        )
    return tuple(refs)


def _extract_kv(line: str) -> tuple[str, str] | None:
    match = _KEY_VALUE_LINE_RE.match(line)
    if not match:
        return None
    raw_key = match.group(1) or match.group(2) or match.group(3) or ""
    raw_val = match.group(4) or ""
    key = raw_key.strip().strip("`*")
    val = raw_val.strip()
    if val.startswith("`") and val.endswith("`") and len(val) >= 2:
        val = val[1:-1].strip()
    return key, val


def _normalize_fact_key(raw_key: str) -> str:
    return re.sub(r"[^a-z0-9_.-]+", "_", _normalize_token(raw_key)).strip("_") or "fact"


def parse_operation_sheet(rel_path: str, content: str) -> OperationalSheetDocument:
    """Parse an operational context sheet aligned with compass-harness Spec 10."""
    topic = PurePosixPath(rel_path).stem
    applicable_tasks: tuple[str, ...] = ()
    environment = "all"
    authorized_source: str | None = None
    logical_refs: list[str] = []

    section: str | None = None
    obs_date: str | None = None
    obs_ttl: str | None = None
    obs_method: str | None = None

    example_entries: list[tuple[str, str]] = []
    declared_entries: list[tuple[str, str]] = []
    observed_entries: list[tuple[str, str]] = []
    missing_declared_keys: list[str] = []
    missing_declared_placeholder = False
    missing_observed_placeholder = False

    for line in _iter_non_fenced_lines(content):
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.startswith("#"):
            heading = _normalize_token(stripped.lstrip("#").strip())
            if heading.startswith(("ejemplo", "example")):
                section = "example"
            elif heading.startswith(("valor declarado", "declared")):
                section = "declared"
            elif heading.startswith(("hecho observado", "observed", "observado")):
                section = "observed"
            elif heading.startswith(("referencias", "logical references")):
                section = "refs"
            elif heading.startswith(("manejo de datos", "missing", "2.", "3.")):
                section = "other"
            continue

        for ref_token in re.findall(r"`((?:env|secret):[^`]+)`", stripped):
            if ref_token not in logical_refs:
                logical_refs.append(ref_token)

        kv = _extract_kv(stripped)
        if kv is None:
            if section == "declared" and _is_placeholder(stripped.lstrip("-* ")):
                missing_declared_placeholder = True
            elif section == "observed" and _is_placeholder(stripped.lstrip("-* ")):
                missing_observed_placeholder = True
            continue

        raw_key, raw_val = kv
        norm_key = _normalize_token(raw_key)

        if section is None:
            if norm_key in {"tema", "topic"} and raw_val and not _is_placeholder(raw_val):
                topic = raw_val.strip("`*_ ")
            elif norm_key in {"tareas aplicables", "applicable tasks"} and not _is_placeholder(
                raw_val
            ):
                applicable_tasks = tuple(
                    item.strip("`*_ ") for item in re.split(r"[,;]", raw_val) if item.strip("`*_ ")
                )
            elif norm_key in {"entorno", "environment"} and raw_val and not _is_placeholder(
                raw_val
            ):
                environment = raw_val.strip("`*_ ")
            elif norm_key in {"fuente autorizada", "authorized source"} and not _is_placeholder(
                raw_val
            ):
                authorized_source = raw_val.strip("`*_ ")
            continue

        if section == "refs":
            continue

        if section == "observed":
            if norm_key in {"fecha", "date"}:
                if not _is_placeholder(raw_val):
                    obs_date = raw_val.strip("`*_ ")
                continue
            if norm_key in {"vigencia", "ttl", "validity"}:
                if not _is_placeholder(raw_val):
                    obs_ttl = raw_val.strip("`*_ ")
                continue
            if norm_key in {"verificacion", "verification"}:
                if not _is_placeholder(raw_val):
                    obs_method = raw_val.strip("`*_ ")
                continue
            if _is_placeholder(raw_val):
                missing_observed_placeholder = True
                continue
            fact_key = _normalize_fact_key(raw_key)
            fact_val = raw_val
            if norm_key in {"observacion", "observation"}:
                inner = _INNER_KV_RE.match(raw_val)
                if inner and inner.group(1).lower() not in {"http", "https"}:
                    fact_key = _normalize_fact_key(inner.group(1))
                    fact_val = inner.group(2).strip().strip("`")
            observed_entries.append((fact_key, fact_val))
            continue

        if section == "example" and not _is_placeholder(raw_val):
            example_entries.append((_normalize_fact_key(raw_key), raw_val))
        elif section == "declared":
            fact_key = _normalize_fact_key(raw_key)
            if _is_placeholder(raw_val):
                missing_declared_placeholder = True
                if fact_key not in missing_declared_keys:
                    missing_declared_keys.append(fact_key)
            else:
                declared_entries.append((fact_key, raw_val))

    source_label = f"sheet:{rel_path}"
    example_facts = tuple(
        OperationalFact(
            topic=topic,
            key=k,
            value=v,
            level=OperationalFactLevel.EXAMPLE,
            source=source_label,
            environment=environment,
        )
        for k, v in example_entries
    )
    declared_facts = tuple(
        OperationalFact(
            topic=topic,
            key=k,
            value=v,
            level=OperationalFactLevel.DECLARED,
            source=source_label,
            environment=environment,
        )
        for k, v in declared_entries
    )
    observed_facts = tuple(
        OperationalFact(
            topic=topic,
            key=k,
            value=v,
            level=OperationalFactLevel.OBSERVED,
            source=source_label,
            environment=environment,
            observed_at=obs_date,
            ttl=obs_ttl,
            verification_method=obs_method,
        )
        for k, v in observed_entries
    )
    return OperationalSheetDocument(
        relative_path=rel_path,
        topic=topic,
        applicable_tasks=applicable_tasks,
        environment=environment,
        authorized_source=authorized_source,
        logical_refs=tuple(logical_refs),
        example_facts=example_facts,
        declared_facts=declared_facts,
        observed_facts=observed_facts,
        missing_declared_keys=tuple(missing_declared_keys),
        missing_declared_placeholder=missing_declared_placeholder,
        missing_observed_placeholder=missing_observed_placeholder,
    )


def _evaluate_observed_freshness(fact: OperationalFact, now_utc: datetime) -> OperationalFact:
    if fact.level != OperationalFactLevel.OBSERVED:
        return fact
    observed_dt = _parse_utc_timestamp(fact.observed_at)
    ttl_delta = parse_ttl_duration(fact.ttl)
    if observed_dt is None or ttl_delta is None:
        return replace(fact, freshness=OperationalFreshness.EXPIRED)
    valid_until_dt = observed_dt + ttl_delta
    freshness = (
        OperationalFreshness.EXPIRED
        if now_utc > valid_until_dt
        else OperationalFreshness.VALID
    )
    return replace(
        fact,
        observed_at=observed_dt.isoformat(),
        valid_until=valid_until_dt.isoformat(),
        freshness=freshness,
    )


def _extract_effective_environment(
    task_text: str,
    config: OperationalContextConfig,
    refs: Sequence[OperationalSheetRef] = (),
) -> str | None:
    env_matches = _ENV_TAG_RE.findall(task_text)
    if env_matches:
        return env_matches[-1].strip()
    if config.default_environment and config.default_environment.strip():
        return config.default_environment.strip()
    # Unambiguously infer from non-quoted task text only if one concrete ref env matches
    stripped_quotes = _QUOTED_COPY_RE.sub(" ", task_text)
    task_tokens = _tokenize(stripped_quotes)
    if "produccion" in task_tokens:
        task_tokens.add("production")
    if "production" in task_tokens:
        task_tokens.add("produccion")
    concrete_envs = {
        _normalize_token(ref.environment): ref.environment
        for ref in refs
        if _normalize_token(ref.environment) not in _WILDCARD_ENVS
    }
    matched_envs = [
        raw_env for norm_env, raw_env in concrete_envs.items() if norm_env in task_tokens
    ]
    if len(matched_envs) == 1:
        return matched_envs[0]
    return None


def _is_pure_ui_task(task_text: str) -> bool:
    if _ENV_TAG_RE.search(task_text) or _OPS_TAG_RE.search(task_text):
        return False
    stripped_quotes = _QUOTED_COPY_RE.sub(" ", task_text)
    tokens = _tokenize(stripped_quotes)
    has_ui = bool(tokens & _UI_SIGNAL_TOKENS) or "web/" in _normalize_token(stripped_quotes)
    has_strong_ops = bool(tokens & _STRONG_OPS_TOKENS)
    return has_ui and not has_strong_ops


def _env_matches(sheet_env: str, target_env: str | None) -> bool:
    norm_sheet = _normalize_token(sheet_env)
    if norm_sheet in _WILDCARD_ENVS or target_env is None:
        return True
    return norm_sheet == _normalize_token(target_env)


def _sheet_matches_task(
    ref: OperationalSheetRef, task_tokens: set[str], ops_tags: set[str]
) -> bool:
    if _normalize_token(ref.topic) in ops_tags:
        return True
    ref_tokens = _tokenize(ref.topic)
    for item in ref.applicable_tasks:
        ref_tokens |= _tokenize(item)
    return bool(task_tokens & ref_tokens)


def _resolve_safe_sheet_path(ops_dir: Path, rel_path: str) -> Path | None:
    raw = rel_path.strip().replace("\\", "/")
    if not raw or raw.startswith("/"):
        return None
    posix = PurePosixPath(raw)
    if ".." in posix.parts:
        return None
    for part in posix.parts:
        low = part.lower()
        if (
            low == "private_local.md"
            or low.endswith(".private.md")
            or low == ".env"
            or low.startswith(".env.")
        ):
            return None
    try:
        ops_resolved = ops_dir.resolve()
        candidate = ops_dir / raw
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_relative_to(ops_resolved) or not resolved.is_file():
        return None
    return resolved


def _match_project_config(
    config: OperationalContextConfig,
    repo_path: Path,
    repo_alias: str | None,
) -> ProjectOperationalConfig | None:
    resolved_repo = repo_path.resolve()
    for proj in config.projects.values():
        if proj.repo_path:
            try:
                if Path(proj.repo_path).resolve() == resolved_repo:
                    return proj
            except OSError:
                continue
    key = repo_alias or resolved_repo.name
    proj = config.projects.get(key)
    if proj is not None and proj.repo_path is None:
        return proj
    return None


def _sanitize_fact(fact: OperationalFact) -> tuple[OperationalFact, int]:
    clean_val, r1 = sanitize_operational_text(fact.value)
    clean_method = fact.verification_method
    r2: tuple[str, ...] = ()
    if clean_method:
        clean_method, r2 = sanitize_operational_text(clean_method)
    return replace(fact, value=clean_val, verification_method=clean_method), len(r1) + len(r2)


def _norm_fact_value(value: str) -> str:
    return " ".join(value.strip().split())


def _effective_doc_env(doc_env: str, effective_env: str | None) -> str:
    if _normalize_token(doc_env) in _WILDCARD_ENVS and effective_env:
        return effective_env
    return doc_env


def _collect_installation_facts(
    *,
    project_cfg: ProjectOperationalConfig | None,
    selected_docs: Sequence[OperationalSheetDocument],
    effective_env: str | None,
    task_tokens: set[str],
    ops_tags: set[str],
    ambiguous_topics: set[str],
    now_utc: datetime,
    omissions: list[OperationalOmission],
) -> list[OperationalFact]:
    if project_cfg is None:
        return []
    selected_topics: set[str] = {_normalize_token(doc.topic) for doc in selected_docs}
    collected: list[OperationalFact] = []
    for inst in project_cfg.facts:
        inst_topic_norm = _normalize_token(inst.topic)
        if inst_topic_norm in ambiguous_topics:
            omissions.append(
                OperationalOmission(f"install:{inst.topic}:{inst.key}", "ambiguous_environment")
            )
            continue
        if not _env_matches(inst.environment, effective_env):
            omissions.append(
                OperationalOmission(f"install:{inst.topic}:{inst.key}", "environment_mismatch")
            )
            continue
        topic_matches_sheet = (
            inst_topic_norm in selected_topics or inst_topic_norm in _WILDCARD_ENVS
        )
        topic_matches_task = bool(
            (not selected_docs)
            and (
                inst_topic_norm in ops_tags
                or (
                    bool(task_tokens & _STRONG_OPS_TOKENS)
                    and bool(task_tokens & _tokenize(inst.topic))
                )
            )
        )
        if not (topic_matches_sheet or topic_matches_task):
            omissions.append(
                OperationalOmission(f"install:{inst.topic}:{inst.key}", "irrelevant_topic")
            )
            continue
        inst_env = _effective_doc_env(inst.environment, effective_env)
        fact = OperationalFact(
            topic=inst.topic,
            key=inst.key,
            value=inst.value,
            level=inst.level,
            source=inst.source,
            environment=inst_env,
            observed_at=inst.observed_at,
            ttl=inst.ttl,
        )
        collected.append(_evaluate_observed_freshness(fact, now_utc))
    return collected


def _run_authorized_probes(
    *,
    project_cfg: ProjectOperationalConfig | None,
    selected_docs: Sequence[OperationalSheetDocument],
    effective_env: str | None,
    probe_runner: _ProbeRunnerLike | None,
    max_probe_timeout_sec: int | None,
    now_utc: datetime,
    resolved_at: str,
    raw_facts: list[OperationalFact],
    issues: list[OperationalIssue],
) -> int:
    if project_cfg is None or probe_runner is None:
        return 0
    redactions = 0
    executed: set[str] = set()
    for doc in selected_docs:
        if not doc.authorized_source:
            continue
        target_env = _effective_doc_env(doc.environment, effective_env)
        for probe in project_cfg.probes:
            if probe.id != doc.authorized_source or not _env_matches(probe.environment, target_env):
                continue
            if probe.topic and _normalize_token(probe.topic) not in {
                _normalize_token(doc.topic),
                *_WILDCARD_ENVS,
            }:
                continue
            probe_env = target_env or probe.environment
            has_valid_obs = any(
                f.level == OperationalFactLevel.OBSERVED
                and f.freshness == OperationalFreshness.VALID
                and _normalize_token(f.environment) == _normalize_token(probe_env)
                and f.key == probe.fact_key
                for f in raw_facts
            )
            if (not probe.verify_on_resolve and has_valid_obs) or probe.id in executed:
                continue
            executed.add(probe.id)
            probe_res = probe_runner.run_probe(probe, max_timeout_sec=max_probe_timeout_sec)
            redactions += probe_res.redactions_applied
            if probe_res.ok and probe_res.value is not None and probe_res.value.strip():
                probe_fact = OperationalFact(
                    topic=doc.topic,
                    key=probe.fact_key,
                    value=probe_res.value.strip(),
                    level=OperationalFactLevel.OBSERVED,
                    source=f"probe:{probe.id}",
                    environment=probe_env,
                    observed_at=probe_res.observed_at or resolved_at,
                    ttl=probe.ttl,
                    verification_method=f"authorized_probe:{probe.id}",
                )
                raw_facts.append(_evaluate_observed_freshness(probe_fact, now_utc))
            else:
                issues.append(
                    OperationalIssue(
                        kind=OperationalIssueKind.PROBE_FAILED,
                        topic=doc.topic,
                        environment=probe_env,
                        key=probe.fact_key,
                        message=(
                            f"Authorized probe '{probe.id}' failed: "
                            f"{probe_res.error or 'no output'}."
                        ),
                        sources=(f"probe:{probe.id}",),
                    )
                )
    return redactions


def _evaluate_epistemic_issues(
    *,
    sanitized_facts: Sequence[OperationalFact],
    selected_docs: Sequence[OperationalSheetDocument],
    effective_env: str | None,
) -> list[OperationalIssue]:
    issues: list[OperationalIssue] = []
    by_env_key: dict[tuple[str, str], list[OperationalFact]] = {}
    for fact in sanitized_facts:
        by_env_key.setdefault((_normalize_token(fact.environment), fact.key), []).append(fact)

    for (_env_norm, key), group in by_env_key.items():
        env_display = group[0].environment
        topic_display = group[0].topic
        examples = [f for f in group if f.level == OperationalFactLevel.EXAMPLE]
        declared = [f for f in group if f.level == OperationalFactLevel.DECLARED]
        observed = [f for f in group if f.level == OperationalFactLevel.OBSERVED]
        valid_observed = [f for f in observed if f.freshness == OperationalFreshness.VALID]
        expired_observed = [f for f in observed if f.freshness == OperationalFreshness.EXPIRED]

        if expired_observed and not valid_observed:
            first_exp = expired_observed[0]
            issues.append(
                OperationalIssue(
                    kind=OperationalIssueKind.EXPIRED,
                    topic=topic_display,
                    environment=env_display,
                    key=key,
                    message=(
                        f"Observed fact '{key}' from {first_exp.source} expired "
                        f"(observed_at={first_exp.observed_at or 'unknown'}, "
                        f"ttl={first_exp.ttl or 'unknown'})."
                    ),
                    sources=tuple(f.source for f in expired_observed),
                )
            )

        if valid_observed and examples:
            valid_vals = {_norm_fact_value(f.value) for f in valid_observed}
            for ex in examples:
                if _norm_fact_value(ex.value) not in valid_vals:
                    issues.append(
                        OperationalIssue(
                            kind=OperationalIssueKind.EXAMPLE_MISMATCH,
                            topic=topic_display,
                            environment=env_display,
                            key=key,
                            message=(
                                f"Example '{ex.value}' ({ex.source}) differs from valid observed "
                                f"'{valid_observed[0].value}' ({valid_observed[0].source}); "
                                "do NOT promote example to requirement."
                            ),
                            sources=(ex.source, valid_observed[0].source),
                        )
                    )

        auth_facts = declared + (valid_observed if valid_observed else observed)
        if len({_norm_fact_value(f.value) for f in auth_facts}) > 1:
            detail_parts = [f"{f.level.value}={f.value} ({f.source})" for f in auth_facts]
            issues.append(
                OperationalIssue(
                    kind=OperationalIssueKind.CONTRADICTORY,
                    topic=topic_display,
                    environment=env_display,
                    key=key,
                    message=(
                        f"Contradictory operational values for '{key}' in '{env_display}': "
                        + " vs ".join(detail_parts)
                    ),
                    sources=tuple(dict.fromkeys(f.source for f in auth_facts)),
                )
            )

    for doc in selected_docs:
        doc_env = _effective_doc_env(doc.environment, effective_env)
        doc_env_norm = _normalize_token(doc_env or "all")
        for m_key in doc.missing_declared_keys:
            resolved_facts = by_env_key.get((doc_env_norm, m_key), ())
            has_concrete = any(
                f.level == OperationalFactLevel.DECLARED
                or (
                    f.level == OperationalFactLevel.OBSERVED
                    and f.freshness == OperationalFreshness.VALID
                )
                for f in resolved_facts
            )
            if not has_concrete:
                issues.append(
                    OperationalIssue(
                        kind=OperationalIssueKind.MISSING,
                        topic=doc.topic,
                        environment=doc_env,
                        key=m_key,
                        message=(
                            f"Missing concrete value for '{m_key}' in sheet "
                            f"'{doc.relative_path}' ({doc_env})."
                        ),
                        sources=(f"sheet:{doc.relative_path}",),
                    )
                )

        if doc.missing_observed_placeholder:
            has_any_valid_obs = any(
                f.level == OperationalFactLevel.OBSERVED
                and f.freshness == OperationalFreshness.VALID
                and _normalize_token(f.environment) == doc_env_norm
                for f in sanitized_facts
            )
            if not has_any_valid_obs:
                issues.append(
                    OperationalIssue(
                        kind=OperationalIssueKind.MISSING,
                        topic=doc.topic,
                        environment=doc_env,
                        message=(
                            f"Observed fact is pending/missing in sheet "
                            f"'{doc.relative_path}' ({doc_env})."
                        ),
                        sources=(f"sheet:{doc.relative_path}",),
                    )
                )
    return issues


def _compute_discovery_deltas(
    discovery_trace: OperationalTraceSnapshot | None,
    fp_digest: str,
    issue_signatures: Sequence[str],
    now_utc: datetime,
) -> tuple[str, ...]:
    if discovery_trace is None:
        return ()
    deltas: list[str] = []
    if discovery_trace.fingerprint and discovery_trace.fingerprint != fp_digest:
        deltas.append(
            f"Operational context fingerprint changed since Discovery "
            f"({discovery_trace.fingerprint} -> {fp_digest})."
        )
    prev_issues = set(discovery_trace.issue_signatures)
    for sig in issue_signatures:
        if sig not in prev_issues:
            deltas.append(f"New operational issue since Discovery: {sig}.")
    for key, prev_vu in discovery_trace.valid_until_by_key.items():
        vu_dt = _parse_utc_timestamp(prev_vu)
        if vu_dt is not None and now_utc > vu_dt:
            deltas.append(f"Fact '{key}' used in Discovery expired at {prev_vu}.")
    return tuple(deltas)


def resolve_operational_context(
    *,
    workspace_dir: Path,
    repo_path: Path,
    task_text: str,
    config: OperationalContextConfig,
    stage_role: str,
    repo_alias: str | None = None,
    probe_runner: _ProbeRunnerLike | None = None,
    max_probe_timeout_sec: int | None = None,
    now: datetime | None = None,
    discovery_trace: OperationalTraceSnapshot | None = None,
) -> OperationalContextBundle:
    """Select, combine, verify, and redact pertinent operational context without LLM calls."""
    del stage_role  # Selection is uniform; formatting adapts per stage role.
    now_utc = (
        now.astimezone(UTC)
        if now is not None and now.tzinfo is not None
        else (now.replace(tzinfo=UTC) if now is not None else datetime.now(UTC))
    )
    resolved_at = now_utc.isoformat()

    if not config.enabled:
        return OperationalContextBundle(
            environment=None,
            selected_sheets=(),
            facts=(),
            issues=(),
            omissions=(OperationalOmission("operational_context", "disabled_by_config"),),
            redactions_applied=0,
            receipt=OperationalContextReceipt(resolved_at=resolved_at),
        )

    ops_dir = workspace_dir / "docs" / "brain" / "operations"
    index_file = ops_dir / "index.md"
    project_cfg = _match_project_config(config, repo_path, repo_alias)

    refs: tuple[OperationalSheetRef, ...] = ()
    if (
        ops_dir.is_dir()
        and ops_dir.resolve().is_relative_to(workspace_dir.resolve())
        and index_file.is_file()
        and not index_file.is_symlink()
        and index_file.resolve().is_relative_to(ops_dir.resolve())
    ):
        refs = parse_operations_index(index_file.read_text(encoding="utf-8"))

    effective_env = _extract_effective_environment(task_text, config, refs)

    omissions: list[OperationalOmission] = []
    if _is_pure_ui_task(task_text):
        for ref in refs:
            omissions.append(OperationalOmission(ref.relative_path, "irrelevant_ui_task"))
        receipt = OperationalContextReceipt(
            environment=effective_env,
            omissions=tuple(f"{o.item}:{o.reason}" for o in omissions),
            resolved_at=resolved_at,
        )
        return OperationalContextBundle(
            environment=effective_env,
            selected_sheets=(),
            facts=(),
            issues=(),
            omissions=tuple(omissions),
            redactions_applied=0,
            receipt=receipt,
        )

    stripped_task = _QUOTED_COPY_RE.sub(" ", task_text)
    task_tokens = _tokenize(stripped_task)
    ops_tags = {_normalize_token(tag) for tag in _OPS_TAG_RE.findall(task_text)}

    issues: list[OperationalIssue] = []
    raw_facts: list[OperationalFact] = []
    selected_sheets: list[str] = []
    selected_docs: list[OperationalSheetDocument] = []

    topic_matched_refs: list[OperationalSheetRef] = []
    for ref in refs:
        if not _env_matches(ref.environment, effective_env):
            omissions.append(OperationalOmission(ref.relative_path, "environment_mismatch"))
            continue
        if not _sheet_matches_task(ref, task_tokens, ops_tags):
            omissions.append(OperationalOmission(ref.relative_path, "irrelevant_topic"))
            continue
        topic_matched_refs.append(ref)

    ambiguous_topics: set[str] = set()
    if effective_env is None:
        envs_by_topic: dict[str, set[str]] = {}
        for ref in topic_matched_refs:
            norm_env = _normalize_token(ref.environment)
            if norm_env not in _WILDCARD_ENVS:
                envs_by_topic.setdefault(_normalize_token(ref.topic), set()).add(norm_env)
        ambiguous_topics = {
            topic for topic, env_set in envs_by_topic.items() if len(env_set) > 1
        }
        for topic in sorted(ambiguous_topics):
            env_list = ", ".join(sorted(envs_by_topic[topic]))
            issues.append(
                OperationalIssue(
                    kind=OperationalIssueKind.MISSING,
                    topic=topic,
                    environment="unspecified",
                    message=(
                        f"Ambiguous environment for topic '{topic}' ({env_list}); "
                        "specify [env:<name>] or operational_context.default_environment."
                    ),
                    sources=(f"index:{topic}",),
                )
            )

    for ref in topic_matched_refs:
        if (
            effective_env is None
            and _normalize_token(ref.environment) not in _WILDCARD_ENVS
            and _normalize_token(ref.topic) in ambiguous_topics
        ):
            omissions.append(OperationalOmission(ref.relative_path, "ambiguous_environment"))
            continue

        safe_path = _resolve_safe_sheet_path(ops_dir, ref.relative_path)
        if safe_path is None:
            issues.append(
                OperationalIssue(
                    kind=OperationalIssueKind.PATH_BLOCKED,
                    topic=ref.topic,
                    environment=ref.environment,
                    message=(
                        f"Blocked unsafe or missing operational sheet reference "
                        f"'{ref.relative_path}'."
                    ),
                    sources=(f"index:{ref.relative_path}",),
                )
            )
            omissions.append(OperationalOmission(ref.relative_path, "path_blocked"))
            continue

        selected_sheets.append(ref.relative_path)
        doc = parse_operation_sheet(ref.relative_path, safe_path.read_text(encoding="utf-8"))
        selected_docs.append(doc)
        raw_facts.extend(doc.example_facts)
        raw_facts.extend(doc.declared_facts)
        raw_facts.extend(_evaluate_observed_freshness(f, now_utc) for f in doc.observed_facts)

    raw_facts.extend(
        _collect_installation_facts(
            project_cfg=project_cfg,
            selected_docs=selected_docs,
            effective_env=effective_env,
            task_tokens=task_tokens,
            ops_tags=ops_tags,
            ambiguous_topics=ambiguous_topics,
            now_utc=now_utc,
            omissions=omissions,
        )
    )
    redactions_count = _run_authorized_probes(
        project_cfg=project_cfg,
        selected_docs=selected_docs,
        effective_env=effective_env,
        probe_runner=probe_runner,
        max_probe_timeout_sec=max_probe_timeout_sec,
        now_utc=now_utc,
        resolved_at=resolved_at,
        raw_facts=raw_facts,
        issues=issues,
    )

    sanitized_facts: list[OperationalFact] = []
    seen_facts: set[tuple[str, str, str, str, str]] = set()
    for fact in raw_facts:
        clean_fact, n_red = _sanitize_fact(fact)
        redactions_count += n_red
        dedup_key = (
            clean_fact.level.value,
            clean_fact.environment,
            clean_fact.key,
            clean_fact.value,
            clean_fact.source,
        )
        if dedup_key not in seen_facts:
            seen_facts.add(dedup_key)
            sanitized_facts.append(clean_fact)

    issues.extend(
        _evaluate_epistemic_issues(
            sanitized_facts=sanitized_facts,
            selected_docs=selected_docs,
            effective_env=effective_env,
        )
    )

    sanitized_issues: list[OperationalIssue] = []
    for issue in issues:
        clean_msg, reasons = sanitize_operational_text(issue.message)
        redactions_count += len(reasons)
        sanitized_issues.append(replace(issue, message=clean_msg))

    sanitized_omissions: list[OperationalOmission] = []
    for om in omissions:
        clean_item, r1 = sanitize_operational_text(om.item)
        clean_reason, r2 = sanitize_operational_text(om.reason)
        redactions_count += len(r1) + len(r2)
        sanitized_omissions.append(OperationalOmission(clean_item, clean_reason))

    sources = tuple(dict.fromkeys(f.source for f in sanitized_facts))
    issue_signatures = tuple(
        f"{i.kind.value}:{i.topic}:{i.environment}:{i.key or ''}" for i in sanitized_issues
    )
    fp_payload = {
        "env": effective_env,
        "sheets": selected_sheets,
        "facts": [
            (f.topic, f.key, f.value, f.level.value, f.environment, f.freshness.value, f.source)
            for f in sanitized_facts
        ],
        "issues": list(issue_signatures),
    }
    fp_digest = hashlib.sha256(
        json.dumps(fp_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    discovery_deltas = _compute_discovery_deltas(
        discovery_trace, fp_digest, issue_signatures, now_utc
    )

    receipt = OperationalContextReceipt(
        environment=effective_env,
        selected_sheets=tuple(selected_sheets),
        sources=sources,
        facts_count=len(sanitized_facts),
        issues=issue_signatures,
        omissions=tuple(f"{o.item}:{o.reason}" for o in sanitized_omissions),
        redactions_applied=redactions_count,
        fingerprint=fp_digest,
        resolved_at=resolved_at,
    )
    return OperationalContextBundle(
        environment=effective_env,
        selected_sheets=tuple(selected_sheets),
        facts=tuple(sanitized_facts),
        issues=tuple(sanitized_issues),
        omissions=tuple(sanitized_omissions),
        redactions_applied=redactions_count,
        receipt=receipt,
        discovery_deltas=discovery_deltas,
    )


def format_operational_context_for_stage(
    bundle: OperationalContextBundle,
    stage_role: str,
    max_chars: int,
) -> str | None:
    """Format an OperationalContextBundle strictly within max_chars for a pipeline stage."""
    if not bundle.has_content or max_chars <= 0:
        return None

    omission_items: list[str] = [f"{o.item} ({o.reason})" for o in bundle.omissions]
    superseded_examples = {
        (i.environment, i.key)
        for i in bundle.issues
        if i.kind == OperationalIssueKind.EXAMPLE_MISMATCH and i.key is not None
    }
    if superseded_examples:
        omission_items.append("superseded examples omitted in favor of valid observed facts")

    if omission_items:
        shown = "; ".join(omission_items[:6])
        extra = f" (+{len(omission_items) - 6} more)" if len(omission_items) > 6 else ""
        omitted_line = f"Omitted: {shown}{extra}"
    else:
        omitted_line = "Omitted: none"

    header = (
        "Operational Context (On-Demand):\n"
        f"Environment: {bundle.environment or 'unspecified'} | "
        f"Sheets: {', '.join(bundle.selected_sheets) if bundle.selected_sheets else 'none'}"
    )
    if bundle.redactions_applied:
        header += f" | Redactions: {bundle.redactions_applied}"

    body_lines: list[str] = []
    if bundle.discovery_deltas:
        body_lines.append("Changed Since Discovery:")
        for delta in bundle.discovery_deltas:
            body_lines.append(f"- {delta}")

    if bundle.issues:
        body_lines.append("Alerts:")
        for issue in bundle.issues:
            tag = issue.kind.value.upper()
            body_lines.append(f"- [{tag}] ({issue.topic}/{issue.environment}) {issue.message}")

    # Prioritize valid observed facts before other observed, declared, and non-superseded examples
    ordered_facts = sorted(
        bundle.facts,
        key=lambda f: (
            0
            if (
                f.level == OperationalFactLevel.OBSERVED
                and f.freshness == OperationalFreshness.VALID
            )
            else (
                1
                if f.level == OperationalFactLevel.OBSERVED
                else (2 if f.level == OperationalFactLevel.DECLARED else 3)
            ),
            f.key,
        ),
    )
    visible_facts = [
        fact
        for fact in ordered_facts
        if not (
            fact.level == OperationalFactLevel.EXAMPLE
            and (
                stage_role in {"builder", "auditor"}
                or (fact.environment, fact.key) in superseded_examples
            )
        )
    ]

    if visible_facts:
        body_lines.append("Facts:")
        for fact in visible_facts:
            meta = [
                fact.level.value,
                fact.freshness.value,
                f"src={fact.source}",
                f"env={fact.environment}",
            ]
            if fact.observed_at:
                meta.append(f"date={fact.observed_at}")
            if fact.ttl:
                meta.append(f"ttl={fact.ttl}")
            body_lines.append(f"- {fact.key}: {fact.value} [{', '.join(meta)}]")

    if stage_role == "planner":
        body_lines.append(
            "Operational Epistemic Policy (default-PROCEED): Never promote a documentation example "
            "to a production requirement. Keep `SPEC_DECISION: PROCEED` by default; emit "
            "`SPEC_DECISION: NEEDS_HUMAN_DECISION` ONLY when a `MISSING`, `EXPIRED`, or "
            "`CONTRADICTORY` operational fact above is decisive for this task and cannot be "
            "resolved from valid observed facts."
        )

    def _assemble(lines: Sequence[str], omit_text: str) -> str:
        parts = [header, *lines, omit_text]
        return "\n".join(parts)

    full = _assemble(body_lines, omitted_line)
    if len(full) <= max_chars:
        return full

    budget_omitted = (
        f"{omitted_line}; truncated_by_budget"
        if omitted_line != "Omitted: none"
        else "Omitted: truncated_by_budget"
    )
    if len(budget_omitted) > max_chars // 3:
        budget_omitted = "Omitted: truncated_by_budget (details omitted due to char limit)"

    kept_lines: list[str] = []
    for line in body_lines:
        if len(_assemble([*kept_lines, line], budget_omitted)) <= max_chars:
            kept_lines.append(line)
        else:
            break

    trimmed = _assemble(kept_lines, budget_omitted)
    if len(trimmed) <= max_chars:
        return trimmed
    if max_chars <= 3:
        return trimmed[:max_chars]
    return f"{trimmed[: max_chars - 3].rstrip()}..."


def format_operational_trace_block(bundle: OperationalContextBundle) -> str | None:
    """Serialize a secret-free Discovery trace block for persistence inside context_brief."""
    if not bundle.has_content:
        return None
    valid_until_by_key = {
        f"{fact.environment}:{fact.key}": fact.valid_until
        for fact in bundle.facts
        if fact.level == OperationalFactLevel.OBSERVED and fact.valid_until
    }
    payload = {
        "environment": bundle.environment,
        "selected_sheets": list(bundle.selected_sheets),
        "fingerprint": bundle.receipt.fingerprint,
        "valid_until_by_key": valid_until_by_key,
        "issue_signatures": list(bundle.receipt.issues),
        "resolved_at": bundle.receipt.resolved_at,
    }
    raw_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    clean_json, _ = sanitize_operational_text(raw_json)
    return f"{_TRACE_START}\n{clean_json}\n{_TRACE_END}"


def parse_operational_trace_block(text: str | None) -> OperationalTraceSnapshot | None:
    """Parse an operational context Discovery trace block from context_brief."""
    if not text or _TRACE_START not in text:
        return None
    start_idx = text.rfind(_TRACE_START)
    after_start = text[start_idx + len(_TRACE_START) :]
    end_idx = after_start.find(_TRACE_END)
    body = (after_start[:end_idx] if end_idx != -1 else after_start).strip()
    if not body:
        return None
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    raw_sheets = parsed.get("selected_sheets", ())
    raw_vu = parsed.get("valid_until_by_key", {})
    raw_issues = parsed.get("issue_signatures", ())
    return OperationalTraceSnapshot(
        environment=str(parsed["environment"]) if parsed.get("environment") is not None else None,
        selected_sheets=tuple(str(s) for s in raw_sheets) if isinstance(raw_sheets, list) else (),
        fingerprint=str(parsed.get("fingerprint", "")),
        valid_until_by_key=(
            {str(k): str(v) for k, v in raw_vu.items()} if isinstance(raw_vu, dict) else {}
        ),
        issue_signatures=tuple(str(i) for i in raw_issues) if isinstance(raw_issues, list) else (),
        resolved_at=str(parsed.get("resolved_at", "")),
    )
