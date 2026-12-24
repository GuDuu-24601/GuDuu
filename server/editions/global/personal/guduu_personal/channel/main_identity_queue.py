# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""BC-03.2 signed, credential-free requests for one default identity per owner.

The web service writes requests only. MAS and root-identity credentials remain in
an operator process. Repeated requests have the same ID and never reset receipts.
"""
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
from pathlib import Path

NAMESPACE = 'personal-main-channel-v1'
STATES = {'pending', 'ready', 'unavailable', 'needs_review'}


def key_from(path):
    key = Path(path).read_bytes()
    if len(key) != 32:
        raise ValueError('INVALID_PROVISION_KEY')
    return key


def identifier(key, server, owner):
    return hmac.new(key, ('main-identity-v1:' + server + ':' + owner).encode(), hashlib.sha256).hexdigest()


def valid_owner(owner, server):
    return type(owner) is str and re.fullmatch(r'@guduu1[a-z0-9]{38}:' + re.escape(server), owner) is not None


def encode(key, value):
    payload = json.dumps(value, sort_keys=True, separators=(',', ':'))
    return {'payload': value, 'signature': hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()}


def decode(key, path):
    if path.is_symlink() or path.stat().st_size > 8192:
        raise ValueError('INVALID_PROVISION_DOCUMENT')
    envelope = json.loads(path.read_text())
    expected = encode(key, envelope['payload'])['signature']
    if not hmac.compare_digest(expected, envelope['signature']):
        raise ValueError('INVALID_PROVISION_SIGNATURE')
    return envelope['payload']


def atomic(path, value, *, exclusive=False):
    """fsync before publication; exclusive requests cannot overwrite an old intent."""
    fd, temporary = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), 0o600)
            parent = path.parent.stat()
            if os.geteuid() == 0:
                os.fchown(stream.fileno(), parent.st_uid, parent.st_gid)
            json.dump(value, stream, separators=(',', ':'))
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            try:
                os.link(temporary, path)
            except FileExistsError:
                return
        else:
            os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def request_state(server, owner, *, enqueue=False):
    queue = os.environ.get('PERSONAL_MAIN_PROVISION_QUEUE')
    secret = os.environ.get('PERSONAL_MAIN_PROVISION_KEY')
    if not queue or not secret or not valid_owner(owner, server):
        return {'state': 'unavailable'}
    root, key = Path(queue), key_from(secret)
    token = identifier(key, server, owner)
    request = root / (token + '.request.json')
    status = root / (token + '.status.json')
    if status.exists():
        value = decode(key, status)
        if value.get('id') != token or value.get('state') not in STATES:
            raise ValueError('INVALID_PROVISION_STATUS')
        return {'state': value['state']}
    if enqueue:
        atomic(request, encode(key, {'version': 1, 'id': token, 'server': server,
            'owner': owner, 'namespace': NAMESPACE, 'created': int(time.time())}), exclusive=True)
    return {'state': 'pending' if request.exists() else 'unavailable'}
