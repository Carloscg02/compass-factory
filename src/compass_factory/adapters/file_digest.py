"""Incremental fingerprints for worktree and receipt freshness probes."""

import hashlib
import os
from functools import lru_cache
from pathlib import Path


def cached_digest(path: Path, info: os.stat_result) -> bytes:
    key = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return _file_digest(path, key)


@lru_cache(maxsize=16384)
def _file_digest(path: Path, identity: tuple[int, ...]) -> bytes:
    """Cache hashes, never file contents. A replacement or rewrite changes identity."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()
