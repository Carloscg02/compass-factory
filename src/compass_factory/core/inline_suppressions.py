from __future__ import annotations

import io
import re
import tokenize
from collections import Counter
from collections.abc import Sequence

PYTHON_PARSE_UNCERTAIN_MARKER = "<python-parse-uncertain>"
PYTHON_SUFFIXES = frozenset({".py", ".pyi"})
JS_TS_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"})
_PY_DIRECTIVE = re.compile(
    r"#\s*(?:ruff\s*:\s*(?:noqa|disable|file-ignore)\b|flake8\s*:\s*noqa\b|noqa\b"
    r"|type\s*:\s*ignore\b|mypy\s*:\s*(?:ignore-errors|disable-error-code)\b"
    r"|pyright\s*:\s*(?:ignore|basic)\b|pylint\s*:\s*disable\b|nosec\b)", re.IGNORECASE
)
_JS_START = re.compile(
    r"(?P<block>/\*[ \t\r\n]*eslint(?!-)\b)"
    r"|(?P<eslint>eslint-disable(?:-next-line|-line)?)"
    r"|(?P<ts>@ts-(?:ignore|expect-error|nocheck)\b)"
    r"|(?P<tokens>// tokens-ok)", re.IGNORECASE
)
def _normalize(text: str) -> str:
    return " ".join(text.strip().lower().split())
def _raw_python_directives(content: str) -> Counter[str]:
    counter: Counter[str] = Counter()
    for line in content.splitlines():
        if (hash_index := line.find("#")) >= 0:
            _add_python_comment(counter, line[hash_index:])
    return counter
def _add_python_comment(counter: Counter[str], comment: str) -> None:
    matches = list(_PY_DIRECTIVE.finditer(comment))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(comment)
        if directive := _normalize(comment[match.start() : end]):
            counter[directive] += 1
def scan_python_directives(content: str) -> tuple[Counter[str], bool]:
    counter, cleaned = Counter(), content
    try:
        cleaned = content.removeprefix("\ufeff")
        for token in tokenize.generate_tokens(io.StringIO(cleaned).readline):
            if token.type == tokenize.COMMENT:
                _add_python_comment(counter, token.string)
    except Exception:
        try:
            return _raw_python_directives(cleaned), True
        except Exception:
            return Counter(), True
    return counter, False
def scan_js_directives(content: str) -> Counter[str]:
    counter: Counter[str] = Counter()
    pos, length, line_end = 0, len(content), -1
    while pos < length:
        match = _JS_START.search(content, pos)
        if match is None:
            break
        group = match.lastgroup
        if group == "block":
            next_pos = length if (end := content.find("*/", match.end())) < 0 else end + 2
            text = content[match.start() : next_pos]
        elif group in {"eslint", "ts"}:
            if match.end() > line_end:
                nl = content.find("\n", match.end())
                line_end = length if nl < 0 else nl
            close = content.find("*/", match.end(), line_end)
            stop, next_pos = (close, close + 2) if close >= 0 else (
                line_end, line_end + 1 if line_end < length else line_end)
            text = content[match.start() : stop]
        else:
            text = match.group(0)
            next_pos = match.end()
        if directive := _normalize(text):
            counter[directive] += 1
        pos = max(next_pos, match.end())
    return counter
def scan_suppressions(suffix: str, content: str) -> tuple[Counter[str], bool]:
    if suffix in PYTHON_SUFFIXES:
        return scan_python_directives(content)
    if suffix in JS_TS_SUFFIXES:
        return scan_js_directives(content), False
    return Counter(), False
def added_suppressions(
    suffix: str, status: str, base_content: str | None, candidate_content: str | None, *,
    added_content_lines: Sequence[str] = (), deleted_content_lines: Sequence[str] = (),
) -> tuple[str, ...]:
    try:
        if suffix not in PYTHON_SUFFIXES and suffix not in JS_TS_SUFFIXES:
            return ()
        status_code, uncertain = status.strip().upper(), False
        if base_content is not None and candidate_content is not None:
            base, base_uncertain = scan_suppressions(suffix, base_content)
            candidate, cand_uncertain = scan_suppressions(suffix, candidate_content)
            uncertain = base_uncertain or cand_uncertain
        elif status_code in {"A", "??"} and candidate_content is not None:
            base = Counter()
            candidate, uncertain = scan_suppressions(suffix, candidate_content)
        else:
            base = scan_suppressions(suffix, "\n".join(deleted_content_lines))[0]
            candidate = scan_suppressions(suffix, "\n".join(added_content_lines))[0]
        delta = candidate - base
        markers = [directive for directive in sorted(delta) for _ in range(delta[directive])]
        if uncertain:
            markers.append(PYTHON_PARSE_UNCERTAIN_MARKER)
        return tuple(markers)
    except Exception:
        return (PYTHON_PARSE_UNCERTAIN_MARKER,)
