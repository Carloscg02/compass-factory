"""One account in the home of an agent and in those of its copies.

Whoever works in a copy can write anything in its account: that it is another one, or that the
program has to take its settings, with orders in them, from somewhere. What comes back from a
copy is only what a program renews by itself, and everything else stays as the person left it.
"""

from __future__ import annotations

import base64
import json
import math
import os
import time
from pathlib import Path, PurePosixPath
from typing import Any

from compass_factory.adapters import chat_home

# In the order of opencode, Claude and Codex.
_RENEWED = {
    *("access", "refresh", "expires"),
    *("accessToken", "refreshToken", "expiresAt"),
    *("access_token", "refresh_token", "id_token", "last_refresh"),
}
_LONGEST = 32 * 1024
_OPENAI = "https://api.openai.com/auth"


def share(home: Path, copy: Path, account: str, back: bool = True) -> None:
    """The same account in both places. A program renews it, and the one of before is worthless.

    With ``back`` what was renewed in the copy is kept. Without it, or when there is no account
    in ``home``, the copy gets what there is there. Nothing may be running in the copy.
    """
    _open(copy, account)
    ours, theirs = chat_home.read(home, account), chat_home.read(copy, account)
    if ours is None:
        return chat_home.remove(copy, account)
    if theirs == ours:
        return
    if back and theirs:
        # Never of tomorrow: an account that the person connects later has to win.
        when = min(theirs[1], time.time_ns())
        new = renewed(ours[0], theirs[0]) if when > ours[1] else None
        if new:
            ours = new, when
            chat_home.write(home, account, *ours)
    chat_home.write(copy, account, *ours)


def renewed(before: str, after: str) -> str | None:
    """The account of before with what is new of its tokens. None if there is nothing to take."""
    try:
        old, new = json.loads(before), json.loads(after)
        taken = _take(old, new)
    except (ValueError, RecursionError):
        return None
    return json.dumps(taken, indent=2) if taken != old else None


def _take(old: Any, new: Any) -> Any:
    """ValueError if one of the tokens says that it is of somebody else."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return old
    if old.get("type") != new.get("type"):
        return old  # In opencode it says what the rest of the entry is for.
    taken = dict(old)
    for name, value in old.items():
        if name not in new:
            continue
        if name not in _RENEWED:
            taken[name] = _take(value, new[name])
        elif _alike(value, new[name]):
            if _whose(value) not in (None, _whose(new[name])):
                raise ValueError("of somebody else")
            taken[name] = new[name]
    return taken


def _alike(old: Any, new: Any) -> bool:
    if isinstance(old, str):
        return isinstance(new, str) and 0 < len(new) <= _LONGEST
    return type(old) in (int, float) and type(new) in (int, float) and math.isfinite(new)


def _whose(token: Any) -> tuple[Any, Any] | None:
    """Whom a token says that it is of. It is against a mix-up: who wants to can invent it."""
    parts = token.split(".") if isinstance(token, str) else []
    if len(parts) != 3:
        return None
    try:
        said = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        inside = said.get(_OPENAI) or {}
        return said.get("sub"), inside.get("chatgpt_account_id")
    except (ValueError, AttributeError, RecursionError):
        return None


def _open(copy: Path, account: str) -> None:
    """Whoever works there may have closed the folders in the way."""
    at = copy
    for part in ("", *PurePosixPath(account).parts[:-1]):
        at = at / part
        if at.is_symlink() or not at.is_dir():
            return
        os.chmod(at, 0o700)
