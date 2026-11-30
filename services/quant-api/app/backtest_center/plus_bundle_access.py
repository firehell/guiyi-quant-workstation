"""Coordinate workstation access to one physical Plus bundle."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat

from .errors import BacktestError


@contextmanager
def bundle_access(bundle: Path | None, *, exclusive: bool = False, maintenance: bool = False):
    if bundle is None or not bundle.is_absolute() or not bundle.parent.is_dir():
        if exclusive:
            raise BacktestError("PLUS_LOCAL_BUNDLE_MISSING")
        yield ()
        return
    # The lock lives beside the bundle and survives directory exchange.
    lock = bundle.parent.resolve() / (".guiyi-plus-update.lock" if maintenance else ".guiyi-plus-access.lock")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise BacktestError("PLUS_BUNDLE_LOCK_INVALID")
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BacktestError("PLUS_BUNDLE_BUSY") from None
        # Close rather than unlocking. A surviving engine may still hold this fd.
        yield (fd,)
    finally:
        os.close(fd)
