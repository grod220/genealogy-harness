"""Cross-platform cooperative file locking (POSIX fcntl.flock / Windows msvcrt)."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from typing import IO, Iterator

if os.name == "nt":
    import msvcrt  # type: ignore[import-not-found]
else:
    import fcntl


def _fileno(handle: int | IO[bytes] | IO[str]) -> int:
    return handle if isinstance(handle, int) else handle.fileno()


def lock_exclusive(handle: int | IO[bytes] | IO[str], *, blocking: bool = True) -> None:
    """Acquire an exclusive advisory lock on an open file descriptor or stream."""
    fd = _fileno(handle)
    if os.name == "nt":
        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, mode, 1)
    else:
        flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, flags)


def unlock(handle: int | IO[bytes] | IO[str]) -> None:
    """Release an advisory lock held on an open file descriptor or stream."""
    fd = _fileno(handle)
    if os.name == "nt":
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def exclusive_lock(lock_path: Path, *, blocking: bool = True) -> Iterator[IO[str]]:
    """Context manager opening `lock_path` and holding an exclusive cross-platform lock."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as fh:
        lock_exclusive(fh, blocking=blocking)
        try:
            yield fh
        finally:
            unlock(fh)
