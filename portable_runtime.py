"""Standard-library file locks and UTF-8 console output on Linux and Windows."""

from contextlib import contextmanager
import errno
import os
import sys
import time

if os.name == 'nt':
    import msvcrt
else:
    import fcntl


@contextmanager
def file_lock(path):
    """Hold an exclusive process lock; keep the lock file for future callers."""
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    try:
        if os.name == 'nt':
            # LK_LOCK gives up after ten seconds; retry nonblocking locks so
            # long sign-in or redemption transactions are also serialized.
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    time.sleep(0.1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)
        acquired = True
        yield
    finally:
        try:
            if acquired and os.name == 'nt':
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)


def configure_console():
    """Also support Chinese/emoji when Windows tasks redirect console output."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            reconfigure(encoding='utf-8', errors='replace')
