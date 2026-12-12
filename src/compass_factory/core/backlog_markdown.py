"""Pure Markdown parser and deterministic renderer for docs/brain/backlog.md."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
)

_PRIORITY_RE = re.compile(r"\[(?P<prio>P[0-3])\]", re.IGNORECASE)
_STATUS_TAG_RE = re.compile(
    r"\[(?P<status>OPEN|IN_DISCOVERY|QUEUED|DONE|ARCHIVED|x| )\]",
    re.IGNORECASE,
)
_KEY_COMMENT_RE = re.compile(r"^\s*<!--\s*key\s*:\s*([a-zA-Z0-9._-]+)\s*-->\s*$")
_PHASE_PREFIX_RE = re.compile(r"^(?:phase|fase)\s*:\s*", re.IGNORECASE)
_NUMBERED_ITEM_RE = re.compile(r"^\s*\d+\.\s+(.+)$")

_STANDALONE_SECTIONS = frozenset(
    {
        "standalone features",
        "features",
        "backlog",
        "backlog comprometido",
        "proximas mejoras",
        "ideas",
    }
)


@dataclass(frozen=True, slots=True)
class ParsedBacklogEntry:
    """Normalized item parsed from a Markdown backlog document."""

    title: str
    kind: BacklogItemKind
    priority: BacklogPriority = BacklogPriority.P2
    status: BacklogItemStatus = BacklogItemStatus.OPEN
    summary: str = ""
    details_md: str = ""
    source_key: str = ""
    parent_source_key: str | None = None
    position: int = 0


def _strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def slugify_source_key(text: str, *, prefix: str = "") -> str:
    """Create a deterministic ASCII kebab-case source_key from a title."""
    ascii_text = _strip_accents(text).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if not slug:
        slug = "item"
    if prefix:
        clean_prefix = prefix.strip("-")
        if clean_prefix and not slug.startswith(f"{clean_prefix}-"):
            slug = f"{clean_prefix}-{slug}"
    return slug[:80].strip("-") or "item"


def _normalize_section_name(heading: str) -> str:
    return _strip_accents(heading).strip().lower()


def _extract_tags_and_title(raw_title: str) -> tuple[str, BacklogPriority, BacklogItemStatus]:
    priority = BacklogPriority.P2
    status = BacklogItemStatus.OPEN

    prio_match = _PRIORITY_RE.search(raw_title)
    if prio_match:
        priority = BacklogPriority(prio_match.group("prio").upper())

    status_match = _STATUS_TAG_RE.search(raw_title)
    if status_match:
        token = status_match.group("status")
        if token.lower() == "x":
            status = BacklogItemStatus.DONE
        elif token == " ":
            status = BacklogItemStatus.OPEN
        else:
            status = BacklogItemStatus(token.upper())

    cleaned = _PRIORITY_RE.sub("", raw_title)
    cleaned = _STATUS_TAG_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned, priority, status


def _parse_numbered_item_text(raw_line: str) -> tuple[str, BacklogPriority, BacklogItemStatus, str]:
    body_text = ""
    cleaned_line = raw_line.strip()
    # Handle **Title**: description or **[P1] Title**: description
    colon_match = re.match(r"^\*\*(.+?)\*\*\s*:\s*(.+)$", cleaned_line)
    if colon_match:
        raw_head = colon_match.group(1).strip()
        body_text = colon_match.group(2).strip()
        title, prio, status = _extract_tags_and_title(raw_head)
        return title, prio, status, body_text

    # Handle [x] **Title**: description
    leading_check_match = re.match(
        r"^(\[(?:x| |OPEN|DONE)\]\s+)?\*\*(.+?)\*\*\s*(?::\s*(.+))?$",
        cleaned_line,
        re.IGNORECASE,
    )
    if leading_check_match:
        prefix_tag = leading_check_match.group(1) or ""
        raw_head = f"{prefix_tag}{leading_check_match.group(2)}".strip()
        body_text = (leading_check_match.group(3) or "").strip()
        title, prio, status = _extract_tags_and_title(raw_head)
        return title, prio, status, body_text

    title, prio, status = _extract_tags_and_title(cleaned_line)
    return title, prio, status, body_text


@dataclass
class _DraftEntry:
    title: str
    kind: BacklogItemKind
    priority: BacklogPriority
    status: BacklogItemStatus
    source_key: str | None = None
    parent_draft: _DraftEntry | None = None
    position: int = 0
    lines: list[str] | None = None


def parse_backlog_markdown(text: str) -> list[ParsedBacklogEntry]:
    """Parse a docs/brain/backlog.md (or numbered list backlog) document into entries."""
    drafts: list[_DraftEntry] = []
    current_phase: _DraftEntry | None = None
    current_subitem: _DraftEntry | None = None
    current_target: _DraftEntry | None = None
    phase_child_counts: dict[int, int] = {}

    raw_lines = text.splitlines()
    for line_idx, raw_line in enumerate(raw_lines):
        stripped = raw_line.strip()

        if stripped.startswith("# ") and not stripped.startswith("## "):
            # Top-level document title
            continue

        if stripped.startswith("## "):
            heading_body = stripped[3:].strip()
            has_phase_prefix = bool(_PHASE_PREFIX_RE.match(heading_body))
            clean_heading, prio, status = _extract_tags_and_title(heading_body)
            norm_name = _normalize_section_name(clean_heading)
            is_standalone_section = norm_name in _STANDALONE_SECTIONS
            has_tags = bool(
                _PRIORITY_RE.search(heading_body) or _STATUS_TAG_RE.search(heading_body)
            )
            next_is_key = (
                line_idx + 1 < len(raw_lines)
                and bool(_KEY_COMMENT_RE.match(raw_lines[line_idx + 1]))
            )
            is_section_boundary = (
                has_phase_prefix
                or is_standalone_section
                or current_subitem is None
                or has_tags
                or next_is_key
            )
            if not is_section_boundary:
                if current_target is not None and current_target.lines is not None:
                    current_target.lines.append(raw_line)
                continue

            current_subitem = None
            current_target = None

            if has_phase_prefix:
                raw_phase_title = _PHASE_PREFIX_RE.sub("", heading_body).strip()
                title, prio, status = _extract_tags_and_title(raw_phase_title)
                if title:
                    phase_draft = _DraftEntry(
                        title=title,
                        kind=BacklogItemKind.PHASE,
                        priority=prio,
                        status=status,
                        position=sum(1 for d in drafts if d.kind == BacklogItemKind.PHASE),
                        lines=[],
                    )
                    drafts.append(phase_draft)
                    current_phase = phase_draft
                    current_target = phase_draft
                else:
                    current_phase = None
                continue

            if is_standalone_section:
                current_phase = None
                continue

            title = clean_heading
            if title:
                phase_draft = _DraftEntry(
                    title=title,
                    kind=BacklogItemKind.PHASE,
                    priority=prio,
                    status=status,
                    position=sum(1 for d in drafts if d.kind == BacklogItemKind.PHASE),
                    lines=[],
                )
                drafts.append(phase_draft)
                current_phase = phase_draft
                current_target = phase_draft
            else:
                current_phase = None
            continue

        if stripped.startswith("### "):
            raw_sub = stripped[4:].strip()
            title, prio, status = _extract_tags_and_title(raw_sub)
            if not title:
                continue
            parent_key = id(current_phase) if current_phase is not None else -1
            pos = phase_child_counts.get(parent_key, 0)
            phase_child_counts[parent_key] = pos + 1
            sub_draft = _DraftEntry(
                title=title,
                kind=BacklogItemKind.FEATURE,
                priority=prio,
                status=status,
                parent_draft=current_phase,
                position=pos,
                lines=[],
            )
            drafts.append(sub_draft)
            current_subitem = sub_draft
            current_target = sub_draft
            continue

        key_match = _KEY_COMMENT_RE.match(raw_line)
        if key_match and current_target is not None:
            current_target.source_key = key_match.group(1).strip()
            continue

        if current_subitem is None:
            num_match = _NUMBERED_ITEM_RE.match(raw_line)
            if num_match:
                title, prio, status, inline_body = _parse_numbered_item_text(num_match.group(1))
                if title:
                    parent_key = id(current_phase) if current_phase is not None else -1
                    pos = phase_child_counts.get(parent_key, 0)
                    phase_child_counts[parent_key] = pos + 1
                    num_draft = _DraftEntry(
                        title=title,
                        kind=BacklogItemKind.FEATURE,
                        priority=prio,
                        status=status,
                        parent_draft=current_phase,
                        position=pos,
                        lines=[inline_body] if inline_body else [],
                    )
                    drafts.append(num_draft)
                    current_target = num_draft
                    continue

        if current_target is not None and current_target.lines is not None:
            current_target.lines.append(raw_line)

    used_keys: set[str] = set()
    draft_to_key: dict[int, str] = {}
    entries: list[ParsedBacklogEntry] = []

    for draft in drafts:
        prefix = "phase" if draft.kind == BacklogItemKind.PHASE else ""
        base_key = draft.source_key or slugify_source_key(draft.title, prefix=prefix)
        resolved_key = base_key
        suffix = 2
        while resolved_key in used_keys:
            resolved_key = f"{base_key}-{suffix}"
            suffix += 1
        used_keys.add(resolved_key)
        draft_to_key[id(draft)] = resolved_key

        details_md = "\n".join(draft.lines or []).strip()
        parent_key = (
            draft_to_key.get(id(draft.parent_draft))
            if draft.parent_draft is not None
            else None
        )
        entries.append(
            ParsedBacklogEntry(
                title=draft.title,
                kind=draft.kind,
                priority=draft.priority,
                status=draft.status,
                summary="",
                details_md=details_md,
                source_key=resolved_key,
                parent_source_key=parent_key,
                position=draft.position,
            )
        )

    return entries


def _priority_rank(priority: BacklogPriority) -> int:
    return {"P0": 0, "P1": 1, "P2": 2, "P3": 3}.get(priority.value, 4)


def _format_item_body(item: BacklogItemRecord) -> str:
    summary = item.summary.strip()
    details = item.details_md.strip()
    if summary and details:
        if details.startswith(summary):
            return details
        return f"{summary}\n\n{details}"
    return summary or details


def render_backlog_markdown(
    items: Sequence[BacklogItemRecord],
    repo_alias: str,
) -> str:
    """Deterministically serialize backlog items to canonical docs/brain/backlog.md format."""
    lines: list[str] = [f"# Backlog — {repo_alias.strip()}", ""]

    sort_key = lambda it: (it.position, _priority_rank(it.priority), it.created_at, it.item_id)  # noqa: E731
    phases = sorted([i for i in items if i.kind == BacklogItemKind.PHASE], key=sort_key)
    phase_ids = {p.item_id for p in phases}
    children_by_phase: dict[str, list[BacklogItemRecord]] = {pid: [] for pid in phase_ids}
    standalone: list[BacklogItemRecord] = []

    for item in items:
        if item.kind == BacklogItemKind.PHASE:
            continue
        if item.parent_id and item.parent_id in children_by_phase:
            children_by_phase[item.parent_id].append(item)
        else:
            standalone.append(item)

    used_keys: set[str] = set()

    def _unique_key(item: BacklogItemRecord, *, prefix: str = "") -> str:
        base = item.source_key or slugify_source_key(item.title, prefix=prefix)
        candidate = base
        idx = 2
        while candidate in used_keys:
            candidate = f"{base}-{idx}"
            idx += 1
        used_keys.add(candidate)
        return candidate

    for phase in phases:
        phase_key = _unique_key(phase, prefix="phase")
        lines.append(
            f"## Phase: {phase.title} [{phase.priority.value}] [{phase.status.value}]"
        )
        lines.append(f"<!-- key: {phase_key} -->")
        body = _format_item_body(phase)
        if body:
            lines.append(body)
        lines.append("")

        for child in sorted(children_by_phase[phase.item_id], key=sort_key):
            child_key = _unique_key(child)
            lines.append(
                f"### {child.title} [{child.priority.value}] [{child.status.value}]"
            )
            lines.append(f"<!-- key: {child_key} -->")
            child_body = _format_item_body(child)
            if child_body:
                lines.append(child_body)
            lines.append("")

    standalone_sorted = sorted(standalone, key=sort_key)
    if standalone_sorted:
        lines.append("## Standalone Features")
        lines.append("")
        for feat in standalone_sorted:
            feat_key = _unique_key(feat)
            lines.append(
                f"### [{feat.priority.value}] {feat.title} [{feat.status.value}]"
            )
            lines.append(f"<!-- key: {feat_key} -->")
            feat_body = _format_item_body(feat)
            if feat_body:
                lines.append(feat_body)
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
