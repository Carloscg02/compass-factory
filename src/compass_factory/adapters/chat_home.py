"""Files of kband in the home of an agent, which the agent can write.

What it leaves in the way is never followed: a link could lead to the account of another agent.
"""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import stat
import time
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_IN_THE_WAY = (errno.ENOTDIR, errno.ELOOP)
_SMALL = 256 * 1024


def has(home: Path, place: str) -> bool:
    """Whether there is a file there, without any link on the way."""
    try:
        with _parent(home, place) as (folder, name):
            return stat.S_ISREG(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode)
    except OSError:
        return False


def read(home: Path, place: str) -> tuple[str, int] | None:
    """What a file says and when it was written. None without it, or if it cannot be a small one."""
    try:
        with _parent(home, place) as (folder, name):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with open(os.open(name, flags, dir_fd=folder), "rb") as file:
                known = os.fstat(file.fileno())
                if not stat.S_ISREG(known.st_mode) or known.st_size > _SMALL:
                    return None
                return file.read(_SMALL).decode(), known.st_mtime_ns
    except (OSError, UnicodeDecodeError):
        return None


def share(home: Path, copy: Path, account: str) -> None:
    """The same account in the home of a copy: programs renew it, and the last one is the good one.

    Taken away from ``home``, it is not in the copy either.
    """
    ours, theirs = read(home, account), read(copy, account)
    if ours is None:
        return remove(copy, account)
    if theirs and len(theirs[0]) > 2 and theirs[1] > ours[1]:
        # Never of tomorrow: an account that the person connects later has to win.
        ours = (theirs[0], min(theirs[1], time.time_ns()))
        write(home, account, *ours)
    elif theirs == ours:
        return
    write(copy, account, ours[0], ours[1])


def write(home: Path, place: str, text: str, when: int | None = None) -> None:
    with _parent(home, place, make=True) as (folder, name):
        half = f"{name}.new"
        _unlink(half, folder)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with open(os.open(half, flags, 0o600, dir_fd=folder), "w") as file:
            file.write(text)
        if when is not None:
            os.utime(half, ns=(when, when), dir_fd=folder, follow_symlinks=False)
        try:
            os.replace(half, name, src_dir_fd=folder, dst_dir_fd=folder)
        except IsADirectoryError:
            _unlink(name, folder)
            os.replace(half, name, src_dir_fd=folder, dst_dir_fd=folder)


def remove(home: Path, place: str) -> None:
    """Afterwards nothing is there: neither the file nor what was in the way of it."""
    with contextlib.suppress(FileNotFoundError), _parent(home, place, clear=True) as found:
        _unlink(found[1], found[0])


@contextlib.contextmanager
def _parent(
    home: Path, place: str, *, make: bool = False, clear: bool = False
) -> Iterator[tuple[int, str]]:
    """The folder of a file, open. ``make`` creates it; both take away what is not a folder."""
    *folders, name = PurePosixPath(place).parts
    at = os.open(home, _FOLDER)
    try:
        for folder in folders:
            try:
                inside = os.open(folder, _FOLDER, dir_fd=at)
            except OSError as exc:
                if exc.errno in _IN_THE_WAY and (make or clear):
                    os.unlink(folder, dir_fd=at)
                elif exc.errno != errno.ENOENT:
                    raise
                if not make:
                    raise FileNotFoundError(place) from exc
                os.mkdir(folder, 0o700, dir_fd=at)
                inside = os.open(folder, _FOLDER, dir_fd=at)
            os.close(at)
            at = inside
        yield at, name
    finally:
        os.close(at)


def _unlink(name: str, folder: int) -> None:
    try:
        os.unlink(name, dir_fd=folder)
    except FileNotFoundError:
        pass
    except IsADirectoryError:
        shutil.rmtree(name, dir_fd=folder)
