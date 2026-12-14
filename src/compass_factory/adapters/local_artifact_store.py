"""Local filesystem adapter implementing ArtifactStorePort with strict confinement."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from compass_factory.core.models import ArtifactsConfig, EvidenceArtifact
from compass_factory.ports.artifact_store import (
    ArtifactNotFoundError,
    ArtifactSecurityError,
)

_SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_STEM_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
_STAGING_DIR_NAME = ".staging"
_DIFF_FILENAME = "diff.patch"
_DIFF_MIME_TYPE = "text/x-diff"
_DIFF_TRUNCATED_MARKER = b"\n... [diff truncated]\n"

_MEDIA_TYPES: dict[str, tuple[str, str]] = {
    ".png": ("screenshot", "image/png"),
    ".webp": ("screenshot", "image/webp"),
    ".jpg": ("screenshot", "image/jpeg"),
    ".jpeg": ("screenshot", "image/jpeg"),
    ".mp4": ("video", "video/mp4"),
    ".webm": ("video", "video/webm"),
}


def _validate_task_id(task_id: str) -> str:
    """Validate that task_id is a safe single path segment without traversal."""
    if (
        not task_id
        or task_id in {".", "..", _STAGING_DIR_NAME}
        or ".." in task_id
        or "/" in task_id
        or "\\" in task_id
        or "\x00" in task_id
        or not _SAFE_TASK_ID_RE.fullmatch(task_id)
    ):
        raise ArtifactSecurityError(f"Invalid task_id for artifact store: {task_id!r}")
    return task_id


def _sanitize_media_filename(original_name: str, ext: str, taken_names: set[str]) -> str:
    """Normalize a media filename and disambiguate collisions using -2, -3 suffixes."""
    raw_stem = Path(original_name).stem
    cleaned = _SAFE_STEM_CHARS_RE.sub("_", raw_stem).strip("._")
    if not cleaned:
        cleaned = "artifact"
    if cleaned == "diff" and ext == ".patch":
        cleaned = "artifact"

    candidate = f"{cleaned}{ext}"
    if candidate not in taken_names and candidate != _DIFF_FILENAME:
        taken_names.add(candidate)
        return candidate

    index = 2
    while True:
        candidate = f"{cleaned}-{index}{ext}"
        if candidate not in taken_names and candidate != _DIFF_FILENAME:
            taken_names.add(candidate)
            return candidate
        index += 1


def _iter_safe_files(root_dir: Path) -> list[tuple[str, Path]]:
    """Walk root_dir deterministically, skipping symlinks and escaping entries."""
    resolved_root = root_dir.resolve()
    collected: list[tuple[str, Path]] = []

    for dirpath, dirnames, filenames in os.walk(root_dir, followlinks=False):
        current_dir = Path(dirpath)
        # Prune symlinked subdirectories before descending
        dirnames[:] = sorted(
            name for name in dirnames if not (current_dir / name).is_symlink()
        )
        for filename in sorted(filenames):
            entry = current_dir / filename
            if entry.is_symlink() or not entry.is_file():
                continue
            try:
                resolved_entry = entry.resolve()
            except OSError:
                continue
            if not resolved_entry.is_relative_to(resolved_root):
                continue
            rel_posix = entry.relative_to(root_dir).as_posix()
            collected.append((rel_posix, entry))

    collected.sort(key=lambda item: item[0])
    return collected


def _build_digest(image: Path) -> str | None:
    """Optional fingerprint reported by the native UI test, never a path to load."""
    sidecar = image.with_name(image.name + ".sha256")
    if sidecar.is_symlink() or not sidecar.is_file():
        return None
    with sidecar.open("rb") as stream:
        raw = stream.read(66)
    return raw[:64].decode("ascii") if re.fullmatch(rb"[0-9a-f]{64}\n?", raw) else None


class LocalArtifactStore:
    """Local filesystem artifact store rooted under ArtifactsConfig.root_dir."""

    def __init__(self, config: ArtifactsConfig | None = None) -> None:
        self._config = config or ArtifactsConfig()
        raw_root = self._config.root_dir or Path("artifacts")
        self._root_dir = raw_root.resolve()

    @property
    def root_dir(self) -> Path:
        """Resolved root directory for all stored task artifacts."""
        return self._root_dir

    def _task_dir(self, task_id: str) -> Path:
        """Resolve and confine the directory for a validated task_id."""
        safe_id = _validate_task_id(task_id)
        if self._root_dir.is_symlink():
            raise ArtifactSecurityError("Artifacts root_dir must not be a symlink.")
        task_dir = self._root_dir / safe_id
        if task_dir.is_symlink():
            raise ArtifactSecurityError(f"Task artifact directory must not be a symlink: {safe_id}")
        resolved_task_dir = task_dir.resolve()
        if resolved_task_dir.parent != self._root_dir:
            raise ArtifactSecurityError(f"Task directory escapes artifacts root: {safe_id}")
        return task_dir

    def _remove_if_empty(self, task_dir: Path) -> None:
        """Remove task_dir if it exists and contains no entries."""
        if task_dir.is_dir() and not any(task_dir.iterdir()):
            task_dir.rmdir()

    def prepare_staging_dir(self, task_id: str) -> Path:
        """Create and return `<root_dir>/<task_id>/.staging`."""
        task_dir = self._task_dir(task_id)
        task_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = task_dir / _STAGING_DIR_NAME
        if staging_dir.is_symlink():
            raise ArtifactSecurityError("Staging directory must not be a symlink.")
        staging_dir.mkdir(parents=True, exist_ok=True)
        return staging_dir

    def cleanup_staging_dir(self, task_id: str) -> None:
        """Remove `<root_dir>/<task_id>/.staging` if present."""
        task_dir = self._task_dir(task_id)
        staging_dir = task_dir / _STAGING_DIR_NAME
        if staging_dir.is_symlink():
            raise ArtifactSecurityError("Staging directory must not be a symlink.")
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        self._remove_if_empty(task_dir)

    def collect_media_artifacts(
        self,
        task_id: str,
        source_dirs: Sequence[Path],
        *,
        clear_existing_media: bool = True,
    ) -> tuple[EvidenceArtifact, ...]:
        """Collect allowed screenshots/videos from staging and scan dirs with quotas."""
        task_dir = self._task_dir(task_id)
        if clear_existing_media and task_dir.is_dir():
            self.delete_media_artifacts(task_id)

        if self._config.max_files_per_task == 0:
            return ()

        taken_names: set[str] = set()
        used_bytes = 0
        existing_media_count = 0
        if task_dir.is_dir():
            for entry in sorted(task_dir.iterdir(), key=lambda p: p.name):
                if entry.name == _STAGING_DIR_NAME or entry.is_symlink() or not entry.is_file():
                    continue
                taken_names.add(entry.name)
                used_bytes += entry.stat().st_size
                if entry.name != _DIFF_FILENAME and entry.suffix.lower() in _MEDIA_TYPES:
                    existing_media_count += 1

        seen_dirs: set[Path] = set()
        candidates: list[tuple[Path, str, str, int]] = []
        for src_dir in source_dirs:
            if not src_dir.exists() or src_dir.is_symlink() or not src_dir.is_dir():
                continue
            resolved_src = src_dir.resolve()
            if resolved_src in seen_dirs:
                continue
            seen_dirs.add(resolved_src)
            for _rel_posix, file_path in _iter_safe_files(src_dir):
                ext = file_path.suffix.lower()
                media_info = _MEDIA_TYPES.get(ext)
                if media_info is None:
                    continue
                size_bytes = file_path.stat().st_size
                if size_bytes <= 0 or size_bytes > self._config.max_file_bytes:
                    continue
                kind, mime_type = media_info
                candidates.append((file_path, kind, mime_type, size_bytes))

        collected: list[EvidenceArtifact] = []
        media_count = existing_media_count
        for file_path, kind, mime_type, size_bytes in candidates:
            if media_count >= self._config.max_files_per_task:
                break
            if used_bytes + size_bytes > self._config.max_task_bytes:
                continue

            task_dir.mkdir(parents=True, exist_ok=True)
            dest_name = _sanitize_media_filename(
                file_path.name, file_path.suffix.lower(), taken_names
            )
            dest_path = task_dir / dest_name
            # Never follow a pre-existing destination link. Hash exactly the stored bytes.
            with file_path.open("rb") as source, dest_path.open("xb") as target:
                shutil.copyfileobj(source, target)
            with dest_path.open("rb") as saved:
                sha256 = hashlib.file_digest(saved, "sha256").hexdigest()
            staged = file_path.is_relative_to(task_dir / _STAGING_DIR_NAME)
            build_digest = _build_digest(file_path) if staged else None

            used_bytes += size_bytes
            media_count += 1
            collected.append(
                EvidenceArtifact(
                    path=dest_name,
                    kind=kind,
                    mime_type=mime_type,
                    size_bytes=size_bytes,
                    sha256=sha256,
                    build_digest=build_digest,
                    diagnostic=not staged or not build_digest,
                )
            )

        collected.sort(key=lambda item: item.path)
        return tuple(collected)

    def save_diff_snapshot(self, task_id: str, diff_text: str) -> EvidenceArtifact | None:
        """Persist a bounded unified diff snapshot (`diff.patch`) for a task."""
        task_dir = self._task_dir(task_id)
        diff_path = task_dir / _DIFF_FILENAME

        if not diff_text.strip():
            if diff_path.is_symlink():
                raise ArtifactSecurityError("diff.patch must not be a symlink.")
            if diff_path.exists():
                diff_path.unlink()
            self._remove_if_empty(task_dir)
            return None

        raw_bytes = diff_text.encode("utf-8")
        max_bytes = self._config.max_diff_bytes
        if len(raw_bytes) > max_bytes:
            if max_bytes <= len(_DIFF_TRUNCATED_MARKER):
                final_bytes = _DIFF_TRUNCATED_MARKER[:max_bytes]
            else:
                budget = max_bytes - len(_DIFF_TRUNCATED_MARKER)
                prefix = raw_bytes[:budget].decode("utf-8", errors="ignore").encode("utf-8")
                final_bytes = prefix + _DIFF_TRUNCATED_MARKER
        else:
            final_bytes = raw_bytes

        task_dir.mkdir(parents=True, exist_ok=True)
        if diff_path.is_symlink():
            raise ArtifactSecurityError("diff.patch must not be a symlink.")
        diff_path.write_bytes(final_bytes)
        return EvidenceArtifact(
            path=_DIFF_FILENAME,
            kind="diff",
            mime_type=_DIFF_MIME_TYPE,
            size_bytes=len(final_bytes),
        )

    def list_artifacts(self, task_id: str) -> tuple[EvidenceArtifact, ...]:
        """List all persisted artifacts for a task in deterministic order."""
        task_dir = self._task_dir(task_id)
        if not task_dir.is_dir():
            return ()

        artifacts: list[EvidenceArtifact] = []
        for entry in sorted(task_dir.iterdir(), key=lambda p: p.name):
            if entry.name == _STAGING_DIR_NAME or entry.is_symlink() or not entry.is_file():
                continue
            if entry.name == _DIFF_FILENAME:
                artifacts.append(
                    EvidenceArtifact(
                        path=_DIFF_FILENAME,
                        kind="diff",
                        mime_type=_DIFF_MIME_TYPE,
                        size_bytes=entry.stat().st_size,
                    )
                )
                continue
            media_info = _MEDIA_TYPES.get(entry.suffix.lower())
            if media_info is None:
                continue
            kind, mime_type = media_info
            artifacts.append(
                EvidenceArtifact(
                    path=entry.name,
                    kind=kind,
                    mime_type=mime_type,
                    size_bytes=entry.stat().st_size,
                )
            )
        return tuple(artifacts)

    def resolve_artifact_path(self, task_id: str, relative_path: str) -> Path:
        """Resolve a task artifact path strictly confined to `<root_dir>/<task_id>/`."""
        task_dir = self._task_dir(task_id)
        if (
            not relative_path
            or relative_path.startswith("/")
            or "\\" in relative_path
            or "\x00" in relative_path
        ):
            raise ArtifactSecurityError(f"Unsafe artifact relative path: {relative_path!r}")

        pure = PurePosixPath(relative_path)
        if (
            pure.is_absolute()
            or not pure.parts
            or ".." in pure.parts
            or "." in pure.parts
            or _STAGING_DIR_NAME in pure.parts
        ):
            raise ArtifactSecurityError(f"Unsafe artifact relative path: {relative_path!r}")

        candidate = task_dir
        for part in pure.parts:
            candidate = candidate / part
            if candidate.is_symlink():
                raise ArtifactSecurityError(
                    f"Symlink traversal forbidden in artifact path: {relative_path!r}"
                )

        resolved_task_dir = task_dir.resolve()
        resolved_candidate = candidate.resolve()
        if (
            not resolved_candidate.is_relative_to(resolved_task_dir)
            or resolved_candidate == resolved_task_dir
        ):
            raise ArtifactSecurityError(f"Artifact path escapes task root: {relative_path!r}")

        if not resolved_candidate.exists() or not resolved_candidate.is_file():
            raise ArtifactNotFoundError(f"Artifact not found: {task_id}/{relative_path}")

        return resolved_candidate

    def delete_media_artifacts(self, task_id: str) -> tuple[int, int]:
        """Delete media files for a task while preserving `diff.patch` and `.staging`."""
        task_dir = self._task_dir(task_id)
        if not task_dir.is_dir():
            return 0, 0

        deleted_count = 0
        freed_bytes = 0
        for entry in list(task_dir.iterdir()):
            if entry.name in {_STAGING_DIR_NAME, _DIFF_FILENAME}:
                continue
            if entry.is_symlink():
                entry.unlink()
                deleted_count += 1
            elif entry.is_file():
                freed_bytes += entry.stat().st_size
                entry.unlink()
                deleted_count += 1
            elif entry.is_dir():
                for _, subfile in _iter_safe_files(entry):
                    freed_bytes += subfile.stat().st_size
                    deleted_count += 1
                shutil.rmtree(entry)

        self._remove_if_empty(task_dir)
        return deleted_count, freed_bytes

    def delete_task_artifacts(self, task_id: str) -> tuple[bool, int]:
        """Delete the entire artifact directory for a task."""
        task_dir = self._task_dir(task_id)
        if not task_dir.exists():
            return False, 0
        freed_bytes = self.measure_task_artifacts_bytes(task_id)
        shutil.rmtree(task_dir)
        return True, freed_bytes

    def measure_task_artifacts_bytes(self, task_id: str) -> int:
        """Measure total bytes stored under `<root_dir>/<task_id>/`."""
        task_dir = self._task_dir(task_id)
        if not task_dir.is_dir():
            return 0
        total = 0
        for _, file_path in _iter_safe_files(task_dir):
            total += file_path.stat().st_size
        return total

    def list_task_ids(self) -> tuple[str, ...]:
        """Return sorted valid task IDs that have artifact directories on disk."""
        if not self._root_dir.is_dir():
            return ()
        task_ids: list[str] = []
        for entry in sorted(self._root_dir.iterdir(), key=lambda p: p.name):
            if entry.is_symlink() or not entry.is_dir():
                continue
            try:
                safe_id = _validate_task_id(entry.name)
            except ArtifactSecurityError:
                continue
            task_ids.append(safe_id)
        return tuple(task_ids)
