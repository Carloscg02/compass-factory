"""Telling the devices of the person that an answer is ready (spec 52)."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import sqlite3
import subprocess
import time
import uuid
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request, Response
from support.chat import (
    async_test,
    begin,
    chat_world,
    idle,
    open_thread,
    running_engine,
    serve,
    until,
    wait_idle,
)

from compass_factory.adapters import chat_service, web_push
from compass_factory.adapters.web_push import WebPush, known_service

CONTACT = "https://kband.example"


@pytest.fixture
def service():
    """A push service that keeps what it gets and answers what it is told."""
    app, got = FastAPI(), []
    fake = SimpleNamespace(got=got, status=201, wait=0.0, to="")

    @app.post("/{device}")
    async def push(device: str, request: Request) -> Response:
        got.append((device, dict(request.headers), await request.body()))
        await asyncio.sleep(fake.wait)
        return Response(status_code=fake.status, headers={"location": fake.to})

    with serve(app) as url:
        fake.url = url
        yield fake


@pytest.fixture
def pushing(tmp_path, service):
    """An engine whose unseen answers reach one device."""

    class World:
        async def __aenter__(self):
            self.context = running_engine(tmp_path)
            self.engine = await self.context.__aenter__()
            self.push = WebPush(tmp_path / "push-key.pem", self.engine.store)
            self.engine.on_unseen = self.push.answered
            self.device = f"{service.url}/movil"
            self.engine.store.add_device(self.device, CONTACT)
            return self

        async def __aexit__(self, *error):
            await self.context.__aexit__(*error)

    return World()


def decoded(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@async_test
async def test_an_unseen_answer_is_told_without_saying_what_it_says(pushing, service):
    async with pushing as world:
        tid = await begin(world.engine, "la clave es ZAFIRO")
        await until(lambda: service.got)
        [(device, headers, body)] = service.got
        assert (device, body) == ("movil", b"")
        assert "ZAFIRO" not in str(headers) and "ZAFIRO" in world.engine.store.thread(tid)["title"]
        assert headers["urgency"] == "high" and int(headers["ttl"]) > 0
        # A topic can only have 32 characters of this alphabet.
        assert headers["topic"] == tid and len(tid) == 32
        [notice] = world.push.take(world.device)
        assert notice == {
            "title": "la clave es ZAFIRO",
            "body": "El agente ha respondido.",
            "thread_id": tid,
            "again": False,
        }


@async_test
async def test_what_is_seen_or_stopped_is_not_told(pushing, service):
    async with pushing as world:
        engine = world.engine
        tid = open_thread(engine, "eco 10 5")
        await idle(engine, tid)
        engine.seen(tid)
        engine.send(tid, uuid.uuid4().hex, "eco 500 10")
        engine.cancel(tid)
        await idle(engine, tid)
        await asyncio.sleep(0.5)
        assert service.got == [] and not engine._unseen
        # But one that broke is.
        engine.send(tid, uuid.uuid4().hex, "muere")
        await idle(engine, tid)
        await until(lambda: service.got)
        assert "no pudo" in world.push.take(world.device)[0]["body"]


@async_test
async def test_an_open_channel_does_not_prove_that_somebody_looks(pushing, service):
    async with pushing as world:
        tid = open_thread(world.engine, "eco 10 5")
        world.engine.hub.subscribe(tid)  # A phone that lost its network without a goodbye.
        await until(lambda: service.got)
        # Two in a row, and one look at both.
        service.got.clear()
        for _ in range(2):
            world.engine.send(tid, uuid.uuid4().hex, "hola")
            await idle(world.engine, tid)
        world.engine.seen(tid)
        await asyncio.sleep(0.5)
        assert service.got == []
        # Seen too late, or never told: nothing happens.
        world.engine.seen(tid)
        world.engine.seen("f" * 32)


@async_test
async def test_a_deleted_thread_and_a_restart_are_not_told(pushing, service):
    async with pushing as world:
        gone = await begin(world.engine, "uno")
        await world.engine.delete(gone)
        await asyncio.sleep(0.5)
        assert service.got == []
        gone = await begin(world.engine, "dos")
        await until(lambda: service.got)
        assert len(world.push.take(world.device)) == 1
        kept = await begin(world.engine, "tres")
        await until(lambda: len(service.got) == 2)
        await world.engine.delete(kept)
        await world.engine.delete(gone)
        # Neither the one that waits nor the one that would be repeated.
        assert world.push.take(world.device) == []
        # systemd ends the agent at the same time as the service: it is not a failure to tell.
        service.got.clear()
        tid = open_thread(world.engine, "muere")
        await idle(world.engine, tid)
        assert world.engine.store.page(tid)[-1]["status"] == "failed"
    await asyncio.sleep(0.5)
    assert service.got == []


@async_test
async def test_two_devices_of_the_same_maker_share_the_signature(pushing, service):
    async with pushing as world:
        world.engine.store.add_device(f"{service.url}/tableta", CONTACT)
        await begin(world.engine, "uno")
        await until(lambda: len(service.got) == 2)
        assert len({headers["authorization"] for _, headers, _ in service.got}) == 1


@async_test
async def test_what_a_service_could_not_take_is_tried_again(pushing, service, monkeypatch, caplog):
    monkeypatch.setattr(web_push, "_RETRY", (0.2, 0.2))
    caplog.set_level(logging.CRITICAL)
    async with pushing as world:
        service.status = 503
        await begin(world.engine, "uno")
        await until(lambda: len(service.got) == 3)
        await asyncio.sleep(0.4)
        assert len(service.got) == 3
        # Not when the device already asked for it, nor when it no longer exists.
        await begin(world.engine, "dos")
        await until(lambda: len(service.got) == 4)
        world.push.take(world.device)
        await asyncio.sleep(0.4)
        assert len(service.got) == 4
        service.status = 404
        await begin(world.engine, "tres")
        await until(lambda: not world.engine.store.devices())
        await asyncio.sleep(0.4)
        assert len(service.got) == 5


@async_test
async def test_it_goes_nowhere_else(pushing, service, caplog):
    caplog.set_level(logging.CRITICAL)
    async with pushing as world:
        service.status, service.to = 307, f"{service.url}/otro"
        assert not await world.push.enable(world.device, CONTACT, test=True)
        assert [device for device, _, _ in service.got] == ["movil"]
        # An address that cannot even be written does not stop the others.
        assert not await world.push.enable("https://fcm.googleapis.com/\x01", CONTACT, test=True)
        assert world.engine.store.devices() == []


@async_test
async def test_what_waits_for_a_device_has_a_limit(pushing, service, monkeypatch):
    monkeypatch.setattr(web_push, "_THREADS", 2)
    async with pushing as world:
        for n in (1, 2, 3, 2):
            thread = {"id": str(n), "title": str(n)}
            await world.push.answered(thread, True)
        monkeypatch.setattr(world.push, "_stands", lambda notice: True)
        # The newest one goes last: it is the one that will be repeated.
        assert [n["thread_id"] for n in world.push.take(world.device)] == ["3", "2"]
        for n in range(25):
            await world.push.enable(f"{service.url}/{n}", CONTACT, test=True)
        assert len(world.push._waiting) <= 20 and world.device not in world.push._shown


@async_test
async def test_the_signature_is_what_services_ask_for(pushing, service, tmp_path):
    async with pushing as world:
        await begin(world.engine, "uno")
        await begin(world.engine, "dos")
        await until(lambda: len(service.got) == 2)
        first, second = (headers["authorization"] for _, headers, _ in service.got)
        assert first == second, "Apple refuses one that is renewed within the hour"
        token, key = (part.split("=", 1)[1] for part in first.removeprefix("vapid ").split(", "))
        assert key == world.push.public_key and len(decoded(key)) == 65
        head, claims, signature = token.split(".")
        assert json.loads(decoded(head)) == {"typ": "JWT", "alg": "ES256"}
        said = json.loads(decoded(claims))
        assert (said["aud"], said["sub"]) == (service.url, CONTACT)
        assert 3600 < said["exp"] - time.time() < 24 * 3600
        # openssl itself accepts it, once the two numbers are wrapped as it likes them.
        numbers = [decoded(signature)[:32], decoded(signature)[32:]]
        parts = []
        for number in numbers:
            number = number.lstrip(b"\0")
            number = b"\0" + number if number[0] & 0x80 else number
            parts.append(b"\x02" + bytes([len(number)]) + number)
        whole = b"".join(parts)
        (tmp_path / "sig").write_bytes(b"\x30" + bytes([len(whole)]) + whole)
        private = str(tmp_path / "push-key.pem")
        public = subprocess.run(["openssl", "ec", "-in", private, "-pubout"], capture_output=True)
        (tmp_path / "pub").write_bytes(public.stdout)
        check = ["openssl", "dgst", "-sha256", "-verify", tmp_path / "pub"]
        done = subprocess.run(
            [*check, "-signature", tmp_path / "sig"],
            input=f"{head}.{claims}".encode(),
            capture_output=True,
        )
        assert b"Verified OK" in done.stdout


def test_numbers_of_any_length_are_signed_as_32_bytes():
    der = b"\x30\x08\x02\x01\x05\x02\x03\x00\x80\x01"
    assert web_push._raw_signature(der) == b"\0" * 31 + b"\x05" + b"\0" * 30 + b"\x80\x01"


@async_test
async def test_the_key_is_private_and_stays(tmp_path):
    async with running_engine(tmp_path) as engine:
        path = tmp_path / "push-key.pem"
        # One that was cut short the last time does not count.
        path.with_suffix(".new").write_bytes(b"")
        key = WebPush(path, engine.store).public_key
        assert path.stat().st_mode & 0o777 == 0o600
        assert WebPush(path, engine.store).public_key == key


@async_test
async def test_a_device_that_slept_gets_what_several_threads_said(pushing, service):
    async with pushing as world:
        one, two = await begin(world.engine, "uno"), await begin(world.engine, "dos")
        await until(lambda: len(service.got) == 2)
        assert [n["thread_id"] for n in world.push.take(world.device)] == [one, two]
        # The second waking has nothing new, but a phone has to show something.
        [again] = world.push.take(world.device)
        assert (again["thread_id"], again["again"]) == (two, True)
        assert world.push.take("https://otro") == []


@async_test
async def test_a_service_that_fails_or_is_slow_does_not_touch_the_answer(pushing, service, caplog):
    caplog.set_level(logging.CRITICAL)
    async with pushing as world:
        service.status, service.wait = 500, 0.5
        started = time.monotonic()
        tid = await begin(world.engine, "uno")
        assert time.monotonic() - started < 0.5
        await until(lambda: service.got)
        world.engine.store.add_device("http://127.0.0.1:9/nadie", CONTACT)
        await begin(world.engine, "dos")
        await until(lambda: len(service.got) == 2)
        assert world.engine.store.thread(tid)["status"] == "idle"
        assert len(world.engine.store.devices()) == 2
        # One that is gone is not tried again.
        service.status = 410
        await begin(world.engine, "tres")
        await until(lambda: world.device not in dict(world.engine.store.devices()))


@async_test
async def test_only_the_last_devices_are_kept(tmp_path):
    async with running_engine(tmp_path) as engine:
        for n in range(25):
            engine.store.add_device(f"https://x/{n}", CONTACT)
        kept = [endpoint for endpoint, _ in engine.store.devices()]
        assert len(kept) == 20 and "https://x/24" in kept and "https://x/0" not in kept


@pytest.mark.parametrize(
    ("endpoint", "known"),
    [
        ("https://web.push.apple.com/QOx", True),
        ("https://fcm.googleapis.com/fcm/send/x", True),
        ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
        ("https://wns2-db5p.notify.windows.com/w/?token=x", True),
        ("http://fcm.googleapis.com/x", False),
        ("https://fcm.googleapis.com:8443/x", False),
        ("https://fcm.googleapis.com:nada/x", False),
        ("https://xfcm.googleapis.com/x", False),
        ("https://push.apple.com.example.com/x", False),
        ("https://example.com/#.push.apple.com", False),
        ("https://fcm.googleapis.com@127.0.0.1/x", False),
        ("https://127.0.0.1/x", False),
        ("https://FCM.googleapis.com/x", False),
        ("https://fcm.googleapis.com/\x01", False),
        ("https://fcm.googleapis.com/x y", False),
        ("https://fcm.googleapis.com\\@127.0.0.1/x", False),
        ("https://yo@fcm.googleapis.com/x", False),
        ("https://.push.apple.com/x", False),
        ("https://a..push.apple.com/x", False),
        ("https://xn--a.push.apple.com/x", False),
        ("", False),
    ],
)
def test_only_known_services_are_called(endpoint, known):
    assert known_service(endpoint) is known


def registered(tmp_path) -> int:
    with closing(sqlite3.connect(tmp_path / "chat.db")) as db:
        return db.execute("SELECT count(*) FROM devices").fetchone()[0]


def test_turning_them_on_and_off_through_kband(tmp_path, monkeypatch, service):
    known = lambda endpoint: endpoint.startswith(service.url)  # noqa: E731
    monkeypatch.setattr(chat_service, "known_service", known)
    with chat_world(tmp_path, monkeypatch, push=True) as world:
        http, device = world.http, f"{service.url}/movil"
        assert len(decoded(http.get("/api/chat/meta").json()["push_key"])) == 65
        turn = {"endpoint": device, "contact": CONTACT, "enabled": True, "test": True}
        elsewhere = {**turn, "endpoint": "https://example.com/x"}
        refused = http.post("/api/chat/devices", json=elsewhere)
        assert "no están disponibles" in refused.json()["detail"]
        assert http.post("/api/chat/devices", json=turn).status_code == 204
        assert len(service.got) == 1
        woken = {"endpoint": device}
        [notice] = http.post("/api/chat/notices", json=woken).json()
        assert (notice["title"], notice["thread_id"]) == ("Avisos activados", None)

        body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": "hola"}
        tid = http.post("/api/chat/threads", json=body).json()["id"]
        wait_idle(http, "/api/chat", tid)
        deadline = time.monotonic() + 5
        while len(service.got) < 2:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert http.post("/api/chat/notices", json=woken).json()[0]["thread_id"] == tid

        # The page says that it has the answer.
        body = {"client_id": uuid.uuid4().hex, "text": "hola"}
        assert http.post(f"/api/chat/threads/{tid}/messages", json=body).status_code == 202
        wait_idle(http, "/api/chat", tid)
        assert http.post(f"/api/chat/threads/{tid}/seen", json={}).status_code == 204
        time.sleep(0.5)
        assert len(service.got) == 2

        # Said again when the page opens: no more notices.
        assert http.post("/api/chat/devices", json={**turn, "test": False}).status_code == 204
        assert len(service.got) == 2
        assert http.post("/api/chat/devices", json={**turn, "enabled": False}).status_code == 204
        assert registered(tmp_path) == 0
        # A service that refuses it: the person is told, and nothing is kept.
        service.status = 403
        refused = http.post("/api/chat/devices", json=turn)
        assert (refused.status_code, "no los acepta" in refused.json()["detail"]) == (422, True)
        assert registered(tmp_path) == 0
        assert http.post("/api/chat/notices", json=woken).json() == []


def test_without_openssl_the_chat_works_and_offers_none(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.CRITICAL)
    real = subprocess.run

    def run(args, *more, **options):
        if args[0] == "openssl":
            raise FileNotFoundError("openssl")
        return real(args, *more, **options)

    monkeypatch.setattr(subprocess, "run", run)
    with chat_world(tmp_path, monkeypatch, push=True) as world:
        meta = world.http.get("/api/chat/meta").json()
        assert meta["push_key"] is None and meta["agents"]
        turn = {"endpoint": "https://fcm.googleapis.com/x", "contact": CONTACT}
        assert world.http.post("/api/chat/devices", json=turn).status_code == 422
        assert world.http.post("/api/chat/notices", json=turn).json() == []
