# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read operator-injected key/configuration files: absolute paths, regular files, no symlinks, owner-only read/write, current-user ownership, and bounded size."""

from __future__ import annotations

import os
import stat
from pathlib import Path

MAX_OPERATOR_FILE_BYTES = 64 * 1024


class OperatorFileError(RuntimeError):
    pass


def read_operator_file(path: str, max_bytes: int = MAX_OPERATOR_FILE_BYTES) -> bytes:
    candidate = Path(path)
    if not candidate.is_absolute():
        raise OperatorFileError(f"路徑必須是絕對路徑：{path}")
    try:
        info = os.lstat(candidate)
    except OSError:
        raise OperatorFileError(f"文件不可讀：{path}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise OperatorFileError(f"必須是普通文件：{path}")
    if info.st_mode & 0o077:
        raise OperatorFileError(f"文件權限過寬，只允許屬主讀寫：{path}")
    if info.st_uid != os.geteuid():
        raise OperatorFileError(f"文件必須屬於當前運行用戶：{path}")
    fd = os.open(candidate, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        data = os.read(fd, max_bytes + 1)
    finally:
        os.close(fd)
    if not data or len(data) > max_bytes:
        raise OperatorFileError(f"文件大小不合法：{path}")
    return data
