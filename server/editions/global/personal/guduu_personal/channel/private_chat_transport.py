# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Node-local homeserver requests for one private chat.

Required privacy blocks every unreviewed request, including the node's own homeserver.
Inside room(), only the listed operations of that one room pass, and only to the fixed
internal address; nothing here can reach a model or leave the node.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import os
import re
from urllib.parse import quote

BASE = 'http://synapse:8008'
_room = ContextVar('private_chat_room', default=None)


@contextmanager
def room(identifier):
    if type(identifier) is not str or not re.fullmatch(r'![^/\\?#%\s]{1,254}', identifier):
        raise ValueError('INVALID_ROOM')
    token = _room.set(quote(identifier, safe=''))
    try:
        yield
    finally:
        _room.reset(token)


def _allowed(method, path, query, target):
    user, client = r'%40[^/%]+%3A[^/]+', '/_matrix/client/v3'
    plain = [('GET', client + '/account/whoami'), ('GET', f'{client}/rooms/{target}/state'),
             ('POST', f'{client}/rooms/{target}/invite'), ('POST', f'{client}/join/{target}')]
    patterns = [('GET', rf'{client}/rooms/{re.escape(target)}/event/%24[^/]+'),
                ('PUT', rf'{client}/rooms/{re.escape(target)}/typing/{user}'),
                ('PUT', rf'{client}/rooms/{re.escape(target)}/send/m\.room\.message/private-[0-9a-f]{{32}}(?:-status)?'),
                ('PUT', rf'{client}/profile/{user}/displayname')]
    if not query:
        return (method, path) in plain or any(method == m and re.fullmatch(p, path) for m, p in patterns)
    return method == 'GET' and (path == f'{client}/rooms/{target}/messages'
                                or (path, query) == ('/_synapse/client/guduu-direct-privacy', 'room=' + target))


def protected(request):
    """The rebuilt local request, or None when this is not the homeserver (a model call is reviewed as usual)."""
    target = _room.get()
    if target is None or (request.url.scheme, request.url.host, request.url.port) != ('http', 'synapse', 8008):
        return None
    path, _, query = request.url.raw_path.decode('ascii').partition('?')
    auth = request.headers.get_list('authorization')
    if (os.environ.get('PERSONAL_AI_MATRIX', '').rstrip('/') != BASE or request.url.userinfo
            or not _allowed(request.method, path, query, target)
            or len(auth) != 1 or not auth[0].startswith('Bearer ') or len(auth[0]) > 8192
            or len(request.content) > 100000 or set(request.extensions) - {'timeout'}):
        raise RuntimeError('LOCAL_PRIVACY_PRIVATE_CHAT_MISMATCH')
    headers = {'Authorization': auth[0]}
    if request.content:
        headers['Content-Type'] = 'application/json'
    # Rebuilt, so injected headers cannot travel with it.
    return type(request)(request.method, request.url, headers=headers, content=request.content, extensions=request.extensions)
