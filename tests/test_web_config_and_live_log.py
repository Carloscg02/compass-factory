"""TDD tests for T1: WebConfig, JsonlLiveLogSink, subprocess streaming, and SQLite."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.adapters.local_live_log import JsonlLiveLogSink, LiveLogSecurityError
from compass_factory.adapters.notifiers import JsonlFileNotifier, TelegramNotifier
from compass_factory.adapters.runner_common import execute_subprocess
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import (
    NotificationEvent,
    TaskStatus,
    TelegramInlineButton,
    WebConfig,
)


class _RecordingTelegramClient:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []

    def get_updates(self, *, offset: int | None = None, timeout_sec: int = 20):
        _ = (offset, timeout_sec)
        return ()

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> int:
        _ = inline_keyboard
        self.messages.append((chat_id, text))
        return len(self.messages)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        _ = (callback_query_id, text)

    def edit_message_reply_markup(self, chat_id: int, message_id: int) -> None:
        _ = (chat_id, message_id)


def test_web_config_defaults_cascade_and_telegram_repo_inheritance(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    app_repo = tmp_path / "app-repo"
    app_repo.mkdir()

    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text(
        f"""
db_path: {(tmp_path / 'state' / 'factory.db').as_posix()}
telegram:
  enabled: true
  repos:
    app: {app_repo.as_posix()}
web:
  port: 9090
  cookie_secure: false
  cors_origins:
    - http://localhost:5173
""".strip()
        + "\n",
        encoding="utf-8",
    )

    cfg = CascadeConfigLoader().load(repo_path=repo_dir, global_config_path=global_cfg)
    assert isinstance(cfg.web, WebConfig)
    assert cfg.web.host == "127.0.0.1"
    assert cfg.web.port == 9090
    assert cfg.web.token_env == "COMPASS_WEB_TOKEN"
    assert cfg.web.cookie_name == "compass_session"
    assert cfg.web.cookie_secure is False
    assert cfg.web.cors_origins == ("http://localhost:5173",)
    assert cfg.web.repos == {"app": app_repo}
    assert cfg.web.events_path == (tmp_path / "state" / "events.jsonl").resolve()
    assert cfg.web.live_logs_dir == (tmp_path / "state" / "live_logs").resolve()


@pytest.mark.parametrize(
    "web_yaml",
    [
        "web:\n  port: 0\n",
        "web:\n  port: 70000\n",
        "web:\n  port: true\n",
        "web:\n  host: ''\n",
        "web:\n  token_env: ''\n",
        "web:\n  cookie_secure: 'yes'\n",
        "web:\n  cookie_name: 'bad name;'\n",
        "web:\n  cors_origins: 'http://localhost:5173'\n",
    ],
)
def test_web_config_rejects_invalid_values(tmp_path: Path, web_yaml: str) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "factory.yaml").write_text(web_yaml, encoding="utf-8")

    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(repo_path=repo_dir)


def test_jsonl_live_log_sink_thread_safe_bounded_and_anti_traversal(tmp_path: Path) -> None:
    sink = JsonlLiveLogSink(tmp_path / "live_logs", max_bytes_per_task=450)

    with pytest.raises(LiveLogSecurityError):
        sink.append_line("../escape", stage_id="build", stream="stdout", text="nope")
    with pytest.raises(LiveLogSecurityError):
        sink.read_lines("a/b")

    def worker(idx: int) -> None:
        for j in range(5):
            sink.append_line(
                "task-001",
                stage_id="build",
                stream="stdout",
                text=f"w{idx}-line-{j}",
            )

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    entries = sink.read_lines("task-001", since_seq=0, limit=100)
    assert len(entries) >= 1
    seqs = [entry.seq for entry in entries]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == len(seqs)

    # Byte cap keeps log bounded near max_bytes_per_task
    log_file = tmp_path / "live_logs" / "task-001.jsonl"
    assert log_file.stat().st_size <= 450

    tail = sink.read_lines("task-001", since_seq=entries[0].seq, limit=100)
    assert all(entry.seq > entries[0].seq for entry in tail)

    sink.clear_task_log("task-001")
    assert sink.read_lines("task-001") == ()


def test_execute_subprocess_streams_lines_and_kills_on_timeout_without_deadlock(
    tmp_path: Path,
) -> None:
    seen: list[tuple[str, str, float]] = []
    start = time.monotonic()

    def on_line(stream: str, text: str) -> None:
        seen.append((stream, text, time.monotonic() - start))

    script = (
        "import sys, time\n"
        "print('out-1', flush=True)\n"
        "print('err-1', file=sys.stderr, flush=True)\n"
        "time.sleep(0.05)\n"
        "print('out-2', flush=True)\n"
    )
    outcome = execute_subprocess(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        timeout_sec=5,
        on_output_line=on_line,
    )
    assert outcome.exit_code == 0
    assert not outcome.timed_out
    assert "out-1" in outcome.stdout
    assert "out-2" in outcome.stdout
    assert "err-1" in outcome.stderr
    assert ("stdout", "out-1") in [(s, t) for s, t, _ in seen]
    assert ("stderr", "err-1") in [(s, t) for s, t, _ in seen]
    assert ("stdout", "out-2") in [(s, t) for s, t, _ in seen]

    # Timeout test with child output still streaming
    timeout_seen: list[tuple[str, str]] = []
    slow_script = (
        "import time\n"
        "print('before-sleep', flush=True)\n"
        "time.sleep(10)\n"
    )
    timeout_outcome = execute_subprocess(
        [sys.executable, "-c", slow_script],
        cwd=tmp_path,
        timeout_sec=1,
        on_output_line=lambda s, t: timeout_seen.append((s, t)),
    )
    assert timeout_outcome.timed_out is True
    assert timeout_outcome.exit_code == -1
    assert ("stdout", "before-sleep") in timeout_seen


def test_telegram_notifier_filters_fine_grained_events_while_jsonl_persists_all(
    tmp_path: Path,
) -> None:
    events_file = tmp_path / "events.jsonl"
    jsonl = JsonlFileNotifier(events_file)
    tg_client = _RecordingTelegramClient()
    tg = TelegramNotifier(tg_client, chat_ids=[12345])

    fine_types = (
        "stage_started",
        "stage_completed",
        "discovery_turn_started",
        "discovery_turn_completed",
    )
    for event_type in fine_types:
        evt = NotificationEvent(
            event_type=event_type,
            task_id="task-1",
            repo_path=str(tmp_path),
            title="Demo",
            status=TaskStatus.RUNNING,
            stage_id="build",
            total_cost_usd=0.01,
            message="progress",
            created_at="2026-12-09T00:00:00Z",
        )
        jsonl.notify(evt)
        tg.notify(evt)

    assert tg_client.messages == []

    important = NotificationEvent(
        event_type="task_completed",
        task_id="task-1",
        repo_path=str(tmp_path),
        title="Demo",
        status=TaskStatus.COMPLETED,
        stage_id="completed",
        total_cost_usd=0.05,
        message="Task 'task-1' completed.",
        created_at="2026-12-09T00:01:00Z",
    )
    jsonl.notify(important)
    tg.notify(important)

    assert len(tg_client.messages) == 1
    lines = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
    assert [line["event_type"] for line in lines] == [*fine_types, "task_completed"]


def test_sqlite_store_busy_timeout_and_concurrent_writes(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    with store._connect() as conn:
        row = conn.execute("PRAGMA busy_timeout;").fetchone()
        assert row is not None
        assert int(row[0]) >= 5000

    errors: list[Exception] = []

    def writer(worker_idx: int) -> None:
        try:
            for item_idx in range(10):
                store.create_task(
                    task_id=f"task-w{worker_idx}-{item_idx}",
                    repo_path=str(tmp_path),
                    title=f"Concurrent task {worker_idx}-{item_idx}",
                )
        except Exception as exc:  # pragma: no cover - assertion checks empty
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(store.list_tasks()) == 40


def test_jsonl_live_log_sink_incremental_read_handles_truncation(tmp_path: Path) -> None:
    sink = JsonlLiveLogSink(tmp_path / "live_logs")
    e1 = sink.append_line("task-inc", stage_id="build", stream="stdout", text="line 1")
    e2 = sink.append_line("task-inc", stage_id="build", stream="stdout", text="line 2")
    assert e1 is not None and e2 is not None

    entries, offset = sink.read_lines_incremental("task-inc", byte_offset=0, since_seq=0)
    assert [e.text for e in entries] == ["line 1", "line 2"]
    assert offset > 0

    # Incremental read with no new bytes returns empty at same offset
    entries2, offset2 = sink.read_lines_incremental(
        "task-inc", byte_offset=offset, since_seq=e2.seq
    )
    assert entries2 == ()
    assert offset2 == offset

    # Simulate log truncation/rotation: file smaller than tracked offset resets cleanly
    log_file = tmp_path / "live_logs" / "task-inc.jsonl"
    log_file.write_text("", encoding="utf-8")
    sink.clear_task_log("task-inc")
    e3 = sink.append_line("task-inc", stage_id="build", stream="stdout", text="rotated 1")
    assert e3 is not None
    entries3, offset3 = sink.read_lines_incremental("task-inc", byte_offset=offset, since_seq=0)
    assert [e.text for e in entries3] == ["rotated 1"]
    assert offset3 > 0


def test_execute_subprocess_replaces_invalid_utf8_and_drains_all_lines_on_normal_exit(
    tmp_path: Path,
) -> None:
    seen: list[str] = []

    def slow_cb(_stream: str, line: str) -> None:
        time.sleep(0.015)
        seen.append(line)

    # 180 lines * 0.015s = ~2.7s (>2s) on slow callback + invalid UTF-8 byte in stdout
    script = (
        "import sys\n"
        "sys.stdout.buffer.write(b'bad:\\xff:byte\\n')\n"
        "sys.stdout.buffer.flush()\n"
        "for i in range(180):\n"
        "    print(f'line-{i}', flush=True)\n"
    )
    outcome = execute_subprocess(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        timeout_sec=10,
        on_output_line=slow_cb,
    )
    assert outcome.exit_code == 0
    assert "bad:\ufffd:byte" in outcome.stdout
    assert "line-179" in outcome.stdout
    assert len(seen) == 181

