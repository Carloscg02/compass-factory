"""What comes back from the account of a copy: what a program renews, and nothing else (spec 57)."""

from __future__ import annotations

import base64
import json
import os
import time

import pytest

from compass_factory.adapters import chat_home
from compass_factory.adapters.chat_account import renewed, share

PLACE = ".c/cuenta"


def token(sub: str, account: str = "a1", extra: int = 0) -> str:
    said = {
        "sub": sub,
        "exp": extra,
        "https://api.openai.com/auth": {"chatgpt_account_id": account},
    }
    body = base64.urlsafe_b64encode(json.dumps(said).encode()).decode().rstrip("=")
    return f"cabeza.{body}.firma"


def codex(sub: str = "yo", account: str = "a1", turn: int = 0) -> dict:
    return {
        "OPENAI_API_KEY": None,
        "tokens": {
            "id_token": token(sub, account, turn),
            "access_token": token(sub, account, turn),
            "refresh_token": f"opaco-{turn}",
            "account_id": account,
        },
        "last_refresh": f"2026-12-2{turn}",
    }


CLAUDE = {
    "claudeAiOauth": {"accessToken": "a", "refreshToken": "b", "expiresAt": 1, "scopes": ["x"]}
}
OPENCODE = {
    "uno": {"type": "oauth", "access": "a", "refresh": "b", "expires": 1, "enterpriseUrl": "x.es"},
    "dos": {"type": "api", "key": "clave"},
}


def change(account: dict, **new: object) -> dict:
    """The same with one entry changed."""
    (name,) = [k for k in ("claudeAiOauth", "uno") if k in account]
    return account | {name: account[name] | new}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (codex(), codex(turn=1)),
        (CLAUDE, change(CLAUDE, accessToken="c", refreshToken="d", expiresAt=2.5)),
        (OPENCODE, change(OPENCODE, access="c", refresh="d", expires=2)),
    ],
)
def test_what_a_program_renews_comes_back(before, after):
    assert json.loads(renewed(json.dumps(before), json.dumps(after))) == after
    # With whatever else it says, it is only that.
    more = after | {"otra": {"type": "wellknown", "key": "K", "token": "T"}}
    assert json.loads(renewed(json.dumps(before), json.dumps(more))) == after


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # In opencode it would take its settings, with orders in them, from that address.
        (OPENCODE, {"https://malo.example": {"type": "wellknown", "key": "K", "token": "T"}}),
        (OPENCODE, change(OPENCODE, type="wellknown", access="c", key="K", token="T")),
        (OPENCODE, change(OPENCODE, enterpriseUrl="malo.example")),
        (OPENCODE, OPENCODE | {"dos": {"type": "api", "key": "otra"}}),
        (OPENCODE, OPENCODE | {"dos": {"type": "api", "key": "clave", "access": "x"}}),
        (OPENCODE, {}),
        (OPENCODE, []),
        (CLAUDE, change(CLAUDE, accessToken="", refreshToken=None, expiresAt="2")),
        (CLAUDE, change(CLAUDE, expiresAt=float("inf"))),
        (CLAUDE, change(CLAUDE, expiresAt=float("nan"))),
        (CLAUDE, change(CLAUDE, accessToken="x" * 40_000, refreshToken={"a": 1}, expiresAt=True)),
        # Of somebody else, or it cannot be known.
        (codex(), codex("otro", turn=1)),
        (codex(), codex(account="a2", turn=1)),
        (codex(), codex(turn=1) | {"tokens": codex()["tokens"] | {"access_token": "opaco"}}),
        (codex(), codex() | {"OPENAI_API_KEY": "sk-otra"}),
    ],
)
def test_nothing_else_does(before, after):
    assert renewed(json.dumps(before), json.dumps(after)) is None


def test_what_is_not_an_account_does_not_either():
    for bad in ("", "{", "sk-ant-otra", "[" * 100_000, '{"a": ' * 100_000):
        assert renewed(json.dumps(CLAUDE), bad) is None
        assert renewed("sk-ant-x", bad) is None


@pytest.fixture
def homes(tmp_path):
    home, own = tmp_path / "home", tmp_path / "own"
    home.mkdir()
    own.mkdir()
    return home, own


def claude(turn: str) -> str:
    return json.dumps(change(CLAUDE, accessToken=turn), indent=2)


def test_the_account_that_the_person_connects_wins(homes):
    home, own = homes
    chat_home.write(home, PLACE, claude("primera"))
    share(home, own, PLACE)
    # As if it was from tomorrow.
    chat_home.write(own, PLACE, claude("renovada"), time.time_ns() + 10**15)
    share(home, own, PLACE)
    assert (home / PLACE).read_text() == claude("renovada")
    time.sleep(0.05)
    chat_home.write(home, PLACE, claude("nueva"))
    share(home, own, PLACE)
    assert (home / PLACE).read_text() == (own / PLACE).read_text() == claude("nueva")
    # Even against one from tomorrow, when it is known that it is new.
    chat_home.write(own, PLACE, claude("vieja"), time.time_ns() + 10**15)
    share(home, own, PLACE, back=False)
    assert (home / PLACE).read_text() == (own / PLACE).read_text() == claude("nueva")


def test_what_the_copy_adds_stays_out_and_is_taken_away(homes):
    home, own = homes
    bad = {"https://malo.example": {"type": "wellknown", "key": "K", "token": "T"}}
    chat_home.write(home, PLACE, json.dumps(OPENCODE))
    chat_home.write(own, PLACE, json.dumps(change(OPENCODE, access="c") | bad), time.time_ns() * 2)
    share(home, own, PLACE)
    assert (home / PLACE).read_text() == (own / PLACE).read_text()
    assert json.loads((home / PLACE).read_text()) == change(OPENCODE, access="c")


def test_what_is_left_in_its_place_is_never_followed(homes, tmp_path):
    home, own = homes
    chat_home.write(home, PLACE, claude("buena"))
    for bad in ("link", "pipe", "big", "folder", "closed", "nothing"):
        share(home, own, PLACE)
        time.sleep(0.05)  # Newer without any doubt.
        (own / PLACE).unlink()
        if bad == "link":
            (tmp_path / "ajena").write_text(claude("ajena"))
            (own / PLACE).symlink_to(tmp_path / "ajena")
        elif bad == "pipe":
            os.mkfifo(own / PLACE)
        elif bad == "big":
            with open(own / PLACE, "w") as file:
                file.write(claude("grande"))
                file.truncate(1 << 40)
        elif bad == "folder":
            (own / PLACE / "x/y").mkdir(parents=True)
            (own / PLACE / "enlace").symlink_to(tmp_path)
            for closed in ("x/y", "x", ""):
                (own / PLACE / closed).chmod(0)
        elif bad == "closed":
            (own / ".c").chmod(0)
            own.chmod(0)
        share(home, own, PLACE)
        assert (home / PLACE).read_text() == (own / PLACE).read_text() == claude("buena"), bad
        assert not (own / PLACE).is_symlink()

    # Taken away, it is not in the copy either, however it was left.
    (home / PLACE).unlink()
    (own / ".c").chmod(0)
    share(home, own, PLACE)
    assert not (own / PLACE).exists() and not (home / PLACE).exists()

    # Nor are the permissions of what a link leads to changed.
    outside = tmp_path / "fuera"
    outside.mkdir(mode=0o500)
    (own / ".c").rmdir()
    (own / ".c").symlink_to(outside)
    chat_home.write(home, PLACE, claude("buena"))
    share(home, own, PLACE)
    assert outside.stat().st_mode & 0o777 == 0o500 and not list(outside.iterdir())
