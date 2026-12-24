# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Single-host shared-volume worker lease, released by the OS on process exit."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path


class AlreadyRunning(Exception):
    pass


@contextmanager
def acquire(root):
    # Never unlink: replacing the inode could admit two workers concurrently.
    descriptor = os.open(Path(root) / 'goal-worker.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning('Goal worker already running') from None
        yield
    finally:
        os.close(descriptor)
