"""Pure domain parser and formatter for the Semantic / ADR Decision Gate."""

from __future__ import annotations

import json
import re

from compass_factory.core.models import HumanDecisionPrompt, SpecDecisionOutcome

_SPEC_DECISION_RE = re.compile(
    r"SPEC_DECISION[*`\s]*:[*`\s]*(NEEDS_HUMAN_DECISION|PROCEED)[*`]*",
    re.IGNORECASE,
)
_ADR_LINE_RE = re.compile(r"^\s*(?:Affected\s+)?ADRs?\s*:\s*(.+)$", re.IGNORECASE)
_OPTION_LINE_RE = re.compile(
    r"^\s*(?:Opci[oó]n\s+|Option\s+)?([1-3])[).:]\s+(.+)$",
    re.IGNORECASE,
)
_EXTRA_OPTION_LINE_RE = re.compile(
    r"^\s*(?:Opci[oó]n\s+|Option\s+)?([4-9]|\d{2,})[).:]\s+.+$",
    re.IGNORECASE,
)
_OPTIONS_HEADER_RE = re.compile(r"^\s*(?:Options|Opciones)\s*:\s*$", re.IGNORECASE)
_SUMMARY_PREFIX_RE = re.compile(r"^\s*(?:Summary|Resumen)\s*:\s*", re.IGNORECASE)

_START_DELIM = "---HUMAN_DECISION---"
_END_DELIM = "---END_HUMAN_DECISION---"
_UNEXPLAINED = (
    "El plan necesita una decisión tuya, pero no la explicó en el formato esperado. "
    "Revisa la especificación y responde qué quieres hacer."
)
_IGNORED_ADR_VALUES = frozenset({"none", "ninguno", "ninguna", "-", "n/a", "na"})
_IGNORED_ADR_PREFIXES = ("none", "ninguno", "ninguna", "n/a", "no adr")
_MD_FILE_LINK_RE = re.compile(r"\[([^\]]+)\]\(file://[^)]+\)")
_BARE_FILE_LINK_RE = re.compile(r"file://\S+/([^/\s)]+)")


def sanitize_mobile_links(text: str) -> str:
    """Replace IDE file:// links with short readable names for Telegram mobile screens."""
    cleaned = _MD_FILE_LINK_RE.sub(r"\1", text)
    return _BARE_FILE_LINK_RE.sub(r"\1", cleaned)


def _extract_block(output: str, marker_end: int) -> str:
    """Extract the decision block following the marker or delimited by ---HUMAN_DECISION---."""
    tail = output[marker_end:]
    start_idx = tail.find(_START_DELIM)
    if start_idx == -1:
        # Also allow delimiters if they appeared earlier in output as a fallback
        full_start = output.find(_START_DELIM)
        if full_start != -1:
            after_start = output[full_start + len(_START_DELIM) :]
            end_idx = after_start.find(_END_DELIM)
            return after_start[:end_idx].strip() if end_idx != -1 else after_start.strip()
        return tail.strip()

    after_start = tail[start_idx + len(_START_DELIM) :]
    end_idx = after_start.find(_END_DELIM)
    if end_idx != -1:
        return after_start[:end_idx].strip()
    return after_start.strip()


def _parse_adrs(raw_value: str) -> tuple[str, ...]:
    """Split comma/semicolon-separated ADR identifiers ignoring placeholders."""
    adrs: list[str] = []
    for part in re.split(r"[,;]", raw_value):
        cleaned = part.strip().strip("`")
        if (cleaned.startswith("(") and cleaned.endswith(")")) or (
            cleaned.startswith("[") and cleaned.endswith("]")
        ):
            cleaned = cleaned[1:-1].strip()
        lower = cleaned.lower()
        if (
            not cleaned
            or lower in _IGNORED_ADR_VALUES
            or any(
                lower == prefix or lower.startswith(f"{prefix} ") or lower.startswith(f"{prefix}(")
                for prefix in _IGNORED_ADR_PREFIXES
            )
        ):
            continue
        if cleaned not in adrs:
            adrs.append(cleaned)
    return tuple(adrs)


def parse_spec_decision(output: str) -> tuple[SpecDecisionOutcome, HumanDecisionPrompt | None]:
    """Parse spec output. Without a marker it proceeds. An explicit request always asks."""
    matches = list(_SPEC_DECISION_RE.finditer(output))
    if not matches:
        return SpecDecisionOutcome.PROCEED, None

    last_match = matches[-1]
    if last_match.group(1).upper() != SpecDecisionOutcome.NEEDS_HUMAN_DECISION.value:
        return SpecDecisionOutcome.PROCEED, None

    raw_block = _extract_block(output, last_match.end())
    affected_adrs: list[str] = []
    options: list[str] = []
    summary_lines: list[str] = []

    for raw_line in raw_block.splitlines():
        line = raw_line.strip()
        if not line:
            if summary_lines and summary_lines[-1] != "":
                summary_lines.append("")
            continue

        adr_match = _ADR_LINE_RE.match(line)
        if adr_match:
            for item in _parse_adrs(adr_match.group(1)):
                if item not in affected_adrs:
                    affected_adrs.append(item)
            continue

        if _OPTIONS_HEADER_RE.match(line):
            continue

        opt_match = _OPTION_LINE_RE.match(line)
        if opt_match:
            if len(options) < 3:
                opt_text = sanitize_mobile_links(opt_match.group(2).strip())
                if opt_text:
                    options.append(opt_text)
            continue

        if _EXTRA_OPTION_LINE_RE.match(line):
            continue

        cleaned_line = _SUMMARY_PREFIX_RE.sub("", line).strip()
        if cleaned_line:
            summary_lines.append(cleaned_line)

    summary = sanitize_mobile_links("\n".join(summary_lines).strip())
    if not summary:
        # The agent said it cannot decide. Losing that would build on a guess.
        before = output[: last_match.start()].replace(_START_DELIM, "").strip("*` \n")
        context = before.rsplit("\n\n", 1)[-1].strip()[-400:]
        summary = sanitize_mobile_links("\n\n".join(filter(None, (_UNEXPLAINED, context))))

    return (
        SpecDecisionOutcome.NEEDS_HUMAN_DECISION,
        HumanDecisionPrompt(
            summary=summary,
            affected_adrs=tuple(affected_adrs),
            options=tuple(options),
            raw_block=raw_block,
        ),
    )


def serialize_human_decision(decision: HumanDecisionPrompt) -> str:
    """Serialize a HumanDecisionPrompt into a compact JSON string."""
    payload = {
        "summary": decision.summary,
        "affected_adrs": list(decision.affected_adrs),
        "options": list(decision.options),
        "raw_block": decision.raw_block,
    }
    return json.dumps(payload, ensure_ascii=False)


def deserialize_human_decision(raw_json: str) -> HumanDecisionPrompt:
    """Deserialize and validate a HumanDecisionPrompt JSON payload."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid pending decision JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("Pending decision JSON must be an object.")

    summary = parsed.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("Pending decision JSON must include a non-empty 'summary'.")

    raw_adrs = parsed.get("affected_adrs", ())
    raw_options = parsed.get("options", ())
    raw_block = parsed.get("raw_block", "")
    if not isinstance(raw_adrs, list) or not all(isinstance(item, str) for item in raw_adrs):
        raise ValueError("Pending decision 'affected_adrs' must be a list of strings.")
    if not isinstance(raw_options, list) or not all(isinstance(item, str) for item in raw_options):
        raise ValueError("Pending decision 'options' must be a list of strings.")
    if not isinstance(raw_block, str):
        raise ValueError("Pending decision 'raw_block' must be a string.")

    return HumanDecisionPrompt(
        summary=summary.strip(),
        affected_adrs=tuple(item.strip() for item in raw_adrs if item.strip()),
        options=tuple(item.strip() for item in raw_options[:3] if item.strip()),
        raw_block=raw_block,
    )


def format_decision_for_notification(decision: HumanDecisionPrompt) -> str:
    """Format a HumanDecisionPrompt into a clear mobile-friendly message."""
    lines: list[str] = []
    if decision.affected_adrs:
        lines.append(f"ADRs afectados: {', '.join(decision.affected_adrs)}")
    lines.append(decision.summary)
    if decision.options:
        lines.append("")
        lines.append("Opciones:")
        for idx, option in enumerate(decision.options, start=1):
            lines.append(f"{idx}. {option}")
    return "\n".join(lines)


def extract_decision_context_from_texts(
    decisions_index_md: str | None,
    architecture_md: str | None = None,
    *,
    max_chars: int = 2000,
) -> str | None:
    """Build a bounded ADR and architecture excerpt for the spec stage prompt."""
    if max_chars <= 0:
        return None

    sections: list[str] = []
    if decisions_index_md and decisions_index_md.strip():
        sections.append(f"## ADRs (docs/brain/decisions/index.md)\n{decisions_index_md.strip()}")
    if architecture_md and architecture_md.strip():
        sections.append(f"## Architecture (docs/brain/architecture.md)\n{architecture_md.strip()}")

    if not sections:
        return None

    combined = "\n\n".join(sections)
    if len(combined) <= max_chars:
        return combined
    if max_chars <= 3:
        return combined[:max_chars]
    return f"{combined[: max_chars - 3].rstrip()}..."
