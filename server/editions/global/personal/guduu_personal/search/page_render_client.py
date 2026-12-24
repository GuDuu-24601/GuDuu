# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Local client of the isolated page renderer (distro/page-renderer).

The node sends one reviewed public address over a UNIX socket and gets the final HTML, or
passes single steps to a temporary browser on one site. It never sends an account or a
credential, and no path or command.
"""
import json
import os
from pathlib import Path
import socket
import stat
import struct

SCHEMA = 'guduu-page-render-v1'
SESSION_SCHEMA = 'guduu-browser-session-v1'
LIMIT = 16 * 1024 * 1024
HTML_LIMIT = 2 * 1024 * 1024
BLOCKED = ('redirect_blocked', 'page_unavailable', 'page_too_large', 'unsupported_format')


def endpoint():
    return os.environ.get('PERSONAL_PAGE_RENDERER_SOCKET', '')


def configured():
    return Path(endpoint()).is_absolute()


def _exact(stream, count):
    out = bytearray()
    while len(out) < count:
        block = stream.recv(min(65536, count - len(out)))
        if not block:
            raise ValueError('INCOMPLETE_FRAME')
        out.extend(block)
    return bytes(out)


def _exchange(request, seconds):
    if not configured():
        raise RuntimeError('PAGE_RENDERER_UNAVAILABLE')
    info = os.lstat(endpoint())
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError('SOCKET')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
        stream.settimeout(seconds)
        stream.connect(endpoint())
        raw = json.dumps(request).encode()
        stream.sendall(struct.pack('!I', len(raw)) + raw)
        size = struct.unpack('!I', _exact(stream, 4))[0]
        if not 0 < size <= LIMIT:
            raise ValueError('FRAME_LIMIT')
        result = json.loads(_exact(stream, size))
    if type(result) is not dict or result.get('schema') != request['schema']:
        raise ValueError('RESULT')
    return result


def step(session, op, **fields):
    """One step of an operable browser (distro/page-renderer/session.py); any doubt is RuntimeError."""
    try:
        result = _exchange({'schema': SESSION_SCHEMA, 'op': op, 'session': session, **fields}, 70)
        if type(result.get('state')) is not str:
            raise ValueError('RESULT')
        return result
    except (OSError, ValueError, struct.error) as exc:
        raise RuntimeError('PAGE_RENDERER_UNAVAILABLE') from exc


def render(url):
    """{'state': ..., 'html'?: str, 'http_status'?: int}; any doubt is RuntimeError."""
    try:
        result = _exchange({'schema': SCHEMA, 'url': url}, 55)
        if result.get('url') != url:
            raise ValueError('RESULT')
        if result.get('state') == 'rendered':
            if type(result.get('html')) is not str or len(result['html'].encode()) > HTML_LIMIT:
                raise ValueError('RESULT')
        elif result.get('state') not in BLOCKED or 'html' in result:
            raise ValueError('RESULT')
        return result
    except (OSError, ValueError, TypeError, struct.error):
        raise RuntimeError('PAGE_RENDERER_UNAVAILABLE') from None
