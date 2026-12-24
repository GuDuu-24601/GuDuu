# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit personal-store transactions; accounting journals own their own policy."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3


def enable_wal(path):
    """Startup-only migration, outside a transaction; never change durability."""
    connection = sqlite3.connect(path, timeout=10)
    try:
        mode = connection.execute('PRAGMA journal_mode=WAL').fetchone()[0]
        if mode.lower() != 'wal':
            raise RuntimeError('PERSONAL_WAL_UNAVAILABLE')
    finally:
        connection.close()


@contextmanager
def transaction(path, *, readonly=False, timeout=10, deferred=False):
    """Deferred snapshots reserve a writer only if maintenance actually runs."""
    target = Path(path).resolve().as_uri() + '?mode=ro' if readonly else path
    connection = sqlite3.connect(target, uri=readonly, timeout=timeout, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        if readonly:
            connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN' if readonly or deferred else 'BEGIN IMMEDIATE')
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
