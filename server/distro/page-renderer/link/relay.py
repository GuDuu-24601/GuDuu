# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Execution host: the only command of the link's SSH key. One frame to the renderer socket."""
import socket
import sys

from wire import read, write

PATH = '/run/guduu-page-renderer/api.sock'


def relay(source, target, path=PATH):
    request = read(source)
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(60)
        stream.connect(path)
        with stream.makefile('rwb') as pipe:
            write(pipe, request)
            write(target, read(pipe))


if __name__ == '__main__':
    relay(sys.stdin.buffer, sys.stdout.buffer)
