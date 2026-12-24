# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded JSON frames between the personal API, the renderer service and one container."""
import ipaddress
import json
import struct
from urllib.parse import urlsplit

LIMIT = 16 * 1024 * 1024
HTML_LIMIT = 2 * 1024 * 1024
SCHEMA = 'guduu-page-render-v1'
SESSION_SCHEMA = 'guduu-browser-session-v1'
STATES = ('rendered', 'redirect_blocked', 'page_unavailable', 'page_too_large', 'unsupported_format')


def read(stream):
    def exact(count):
        out = bytearray()
        while len(out) < count:
            block = stream.read(count - len(out))
            if not block:
                raise ValueError('INCOMPLETE_FRAME')
            out.extend(block)
        return bytes(out)
    size = struct.unpack('!I', exact(4))[0]
    if not 0 < size <= LIMIT:
        raise ValueError('FRAME_LIMIT')
    value = json.loads(exact(size))
    if type(value) is not dict:
        raise ValueError('INVALID_FRAME')
    return value


def write(stream, value):
    raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8', 'replace')
    if len(raw) > LIMIT:
        raise ValueError('FRAME_LIMIT')
    stream.write(struct.pack('!I', len(raw)) + raw)
    stream.flush()


def address(url):
    """The same address rules as the node's public page reader."""
    if (type(url) is not str or not url.isascii() or len(url) > 1500
            or any(ord(c) <= 32 or ord(c) == 127 or c == '\\' for c in url)):
        raise ValueError('INVALID_PUBLIC_URL')
    parts = urlsplit(url)
    if (parts.scheme != 'https' or not parts.hostname or parts.username is not None or parts.password is not None
            or parts.port not in (None, 443) or '%' in parts.netloc or parts.fragment):
        raise ValueError('INVALID_PUBLIC_URL')
    return parts


def public_ip(value):
    """The same rule as the node's public page reader."""
    ip = ipaddress.ip_address(value)
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved and
            not (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or
                                      ip in ipaddress.ip_network('64:ff9b::/96'))))
