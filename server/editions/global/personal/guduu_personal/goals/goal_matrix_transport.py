# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Pin the two node-local goal operations to the exact request at dispatch."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
import re
from urllib.parse import quote

from guduu_personal.privacy import privacy_http as httpx

BASE = 'http://synapse:8008'
_active = ContextVar('goal_matrix_operation', default=None)


@contextmanager
def operation(identity, room, *, transaction=None, notice=None):
    # This scope is opened only after resolving the bot for the authenticated owner.
    if not isinstance(room, str) or not re.fullmatch(r'![^/\\?#%\s]{1,254}', room):
        raise ValueError('INVALID_ROOM')
    url = BASE + '/_matrix/client/v3/rooms/' + quote(room, safe='')
    headers = {'Authorization': 'Bearer ' + identity['access_token']}
    if transaction is None and notice is None:
        request = httpx.Request('GET', url + '/state', headers=headers)
    else:
        if not isinstance(transaction, str) or not re.fullmatch('[0-9a-f]{64}', transaction):
            raise ValueError('INVALID_NOTICE')
        request = httpx.Request('PUT', url + '/send/m.room.message/goal-' + transaction,
                                headers=headers, json=notice)
    token = _active.set(request)
    try:
        yield
    finally:
        _active.reset(token)


def protected(request):
    expected = _active.get()
    if expected is None:
        return None
    if (os.environ.get('PERSONAL_AI_MATRIX', '').rstrip('/') != BASE
            or request.url != expected.url or request.method != expected.method
            or request.headers.get_list('authorization') != expected.headers.get_list('authorization')
            or request.content != expected.content or set(request.extensions) - {'timeout'}):
        raise RuntimeError('LOCAL_PRIVACY_GOAL_MATRIX_MISMATCH')
    # Reconstruct the final request so injected headers cannot leave the node.
    return httpx.Request(expected.method, expected.url, headers=expected.headers,
                         content=expected.content, extensions=request.extensions)
