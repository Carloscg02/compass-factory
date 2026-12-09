"""Thread-safe JSONL filesystem adapter implementing LiveLogSinkPort."""

from __future__ import annotations

import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path

from compass_factory.ports.live_log import LiveLogEntry, LiveLogSecurityError

_SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MAX_SEQ_CACHE_ENTRIES = 1024


def validate_task_id(task_id: str) -> str:
    """Validate that task_id is a safe single path segment without traversal."""
    if (
        not task_id
        or task_id in {".", ".."}
        or ".." in task_id
        or "/" in task_id
        or "\\" in task_id
        or "\x00" in task_id
        or not _SAFE_TASK_ID_RE.fullmatch(task_id)
    ):
        raise LiveLogSecurityError(f"Invalid task_id for live log store: {task_id!r}")
    return task_id


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class JsonlLiveLogSink:
    """Bounded, thread-safe per-task JSONL live log sink."""

    def __init__(self, root_dir: Path, *, max_bytes_per_task: int = 2_000_000) -> None:
        if max_bytes_per_task <= 0:
            raise ValueError("max_bytes_per_task must be > 0.")
        self._root_dir = root_dir.resolve()
        self._max_bytes_per_task = max_bytes_per_task
        self._lock = threading.Lock()
        self._seq_by_task: dict[str, int] = {}

    def _task_file(self, task_id: str) -> Path:
        safe_id = validate_task_id(task_id)
        candidate = (self._root_dir / f"{safe_id}.jsonl").resolve()
        if not candidate.is_relative_to(self._root_dir):
            raise LiveLogSecurityError(f"Resolved path escapes live log root: {task_id!r}")
        return candidate

    def _remember_seq_unlocked(self, task_id: str, seq: int) -> None:
        if task_id not in self._seq_by_task and len(self._seq_by_task) >= _MAX_SEQ_CACHE_ENTRIES:
            oldest = next(iter(self._seq_by_task))
            self._seq_by_task.pop(oldest, None)
        self._seq_by_task[task_id] = seq

    def _current_last_seq_unlocked(self, task_id: str, file_path: Path) -> int:
        cached = self._seq_by_task.get(task_id)
        if cached is not None:
            return cached
        last_seq = 0
        if file_path.is_file():
            try:
                with file_path.open("r", encoding="utf-8") as handle:
                    for raw in handle:
                        line = raw.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                            seq = int(obj.get("seq", 0))
                            if seq > last_seq:
                                last_seq = seq
                        except (ValueError, TypeError, AttributeError):
                            continue
            except OSError:
                pass
        self._remember_seq_unlocked(task_id, last_seq)
        return last_seq

    def append_line(
        self,
        task_id: str,
        *,
        stage_id: str,
        stream: str,
        text: str,
    ) -> LiveLogEntry | None:
        """Append one live log entry to `<root_dir>/<task_id>.jsonl` if within byte cap."""
        file_path = self._task_file(task_id)
        with self._lock:
            self._root_dir.mkdir(parents=True, exist_ok=True)
            current_size = file_path.stat().st_size if file_path.is_file() else 0
            if current_size >= self._max_bytes_per_task:
                return None

            next_seq = self._current_last_seq_unlocked(task_id, file_path) + 1
            entry = LiveLogEntry(
                seq=next_seq,
                ts=_utc_now_iso(),
                task_id=task_id,
                stage_id=stage_id,
                stream=stream,
                text=text,
            )
            encoded = (
                json.dumps(
                    {
                        "seq": entry.seq,
                        "ts": entry.ts,
                        "task_id": entry.task_id,
                        "stage_id": entry.stage_id,
                        "stream": entry.stream,
                        "text": entry.text,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            ).encode("utf-8")

            if current_size + len(encoded) > self._max_bytes_per_task:
                return None

            with file_path.open("ab") as handle:
                handle.write(encoded)
            self._remember_seq_unlocked(task_id, next_seq)
            return entry

    def read_lines_incremental(
        self,
        task_id: str,
        *,
        byte_offset: int = 0,
        since_seq: int = 0,
        limit: int = 500,
    ) -> tuple[tuple[LiveLogEntry, ...], int]:
        """Read complete newline-terminated entries starting at byte_offset safely."""
        file_path = self._task_file(task_id)
        if limit <= 0:
            return (), max(0, byte_offset)
        with self._lock:
            try:
                file_size = file_path.stat().st_size
            except OSError:
                return (), 0

            offset = 0 if byte_offset < 0 or file_size < byte_offset else byte_offset
            entries: list[LiveLogEntry] = []
            try:
                with file_path.open("rb") as handle:
                    handle.seek(offset)
                    while len(entries) < limit:
                        raw_line = handle.readline()
                        if not raw_line:
                            break
                        if not raw_line.endswith(b"\n"):
                            break
                        offset += len(raw_line)
                        stripped = raw_line.decode("utf-8", errors="replace").strip()
                        if not stripped:
                            continue
                        try:
                            obj = json.loads(stripped)
                            if not isinstance(obj, dict):
                                continue
                            seq = int(obj["seq"])
                            if seq <= since_seq:
                                continue
                            entries.append(
                                LiveLogEntry(
                                    seq=seq,
                                    ts=str(obj.get("ts", "")),
                                    task_id=str(obj.get("task_id", task_id)),
                                    stage_id=str(obj.get("stage_id", "")),
                                    stream=str(obj.get("stream", "stdout")),
                                    text=str(obj.get("text", "")),
                                )
                            )
                        except (ValueError, TypeError, KeyError):
                            continue
            except OSError:
                return (), 0
            return tuple(entries), offset

    def read_lines(
        self,
        task_id: str,
        *,
        since_seq: int = 0,
        limit: int = 500,
    ) -> tuple[LiveLogEntry, ...]:
        """Read sequenced entries strictly after since_seq, ignoring corrupt/partial lines."""
        entries, _ = self.read_lines_incremental(
            task_id,
            byte_offset=0,
            since_seq=since_seq,
            limit=limit,
        )
        return entries

    def clear_task_log(self, task_id: str) -> None:
        """Delete the live log file for task_id if it exists."""
        file_path = self._task_file(task_id)
        with self._lock:
            self._seq_by_task.pop(task_id, None)
            if file_path.is_file():
                file_path.unlink()
