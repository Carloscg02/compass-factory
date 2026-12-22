"""Pure domain helpers for detecting transient rate limits vs hard quota exhaustion."""

from __future__ import annotations

import re

HARD_QUOTA_SIGNAL_RE = re.compile(
    r"(?:"
    r"\bquota\s+(?:exceeded|exhausted)\b|"
    r"\bout\s+of\s+quota\b|"
    r"\binsufficient[_\s]+quota\b|"
    r"\bexceeded\s+(?:your\s+)?(?:current\s+)?quota\b|"
    r"\busage\s+limit\b|"
    r"\bcredit\s+balance(?:\s+is)?\s+(?:too\s+low|exhausted|depleted)\b|"
    r"\bbilling\s+hard\s+limit\b|"
    r"\b(?:daily|weekly|monthly|plan|account|token)\s+limit\s+(?:reached|exceeded|exhausted)\b"
    r")",
    re.IGNORECASE,
)

COOLDOWN_SIGNAL_RE = re.compile(
    r"(?:"
    r"\b429\b|"
    r"\brate[-_\s]?limit\b|"
    r"\btoo\s+many\s+requests\b|"
    r"\bquota\s+(?:exceeded|exhausted)\b|"
    r"\bout\s+of\s+quota\b|"
    r"\binsufficient[_\s]+quota\b|"
    r"\bexceeded\s+(?:your\s+)?(?:current\s+)?quota\b|"
    r"\bresource_exhausted\b|"
    r"\bwindow\s+exhausted\b|"
    r"\busage\s+limit\b|"
    r"\bcredit\s+balance(?:\s+is)?\s+(?:too\s+low|exhausted|depleted)\b|"
    r"\bbilling\s+hard\s+limit\b|"
    r"\b(?:daily|weekly|monthly|plan|account|token)\s+limit\s+(?:reached|exceeded|exhausted)\b|"
    r"\btry\s+again\s+in\b"
    r")",
    re.IGNORECASE,
)


def is_hard_quota_exhausted(text: str | None) -> bool:
    """Return True when text signals hard quota/billing exhaustion rather than a brief 429."""
    if not text:
        return False
    return bool(HARD_QUOTA_SIGNAL_RE.search(text))
