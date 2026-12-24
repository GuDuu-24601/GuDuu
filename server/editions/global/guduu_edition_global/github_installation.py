# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-pinned GitHub App tokens: one repository, short lived, memory only."""
import base64
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from guduu_editions.files import read_operator_file
from .github_delivery import DeliveryUnavailable, github_request

PERMISSIONS = {'contents': 'write', 'pull_requests': 'write'}


class InstallationToken:
    def __init__(self, config, repository_id, *, request=github_request, clock=time.time):
        if type(config) is not dict or set(config) != {'app_id', 'installation_id', 'private_key_file'}:
            raise ValueError('Explicit GitHub App configuration required')
        if any(type(v) is not int or v <= 0 for v in (config['app_id'], config['installation_id'], repository_id)):
            raise ValueError('Pinned GitHub App and repository IDs required')
        path = config['private_key_file']
        if type(path) is not str or not Path(path).is_absolute() or '..' in Path(path).parts:
            raise ValueError('Absolute operator key path required')
        self.config, self.repository_id = dict(config), repository_id
        self.request, self.clock = request, clock
        self._token, self._expires = '', 0
        self._lock = threading.Lock()

    def _jwt(self, now):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        key = serialization.load_pem_private_key(read_operator_file(self.config['private_key_file']), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise DeliveryUnavailable()
        encode = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b'=')
        body = b'.'.join(encode(json.dumps(value, separators=(',', ':')).encode()) for value in (
            {'alg': 'RS256', 'typ': 'JWT'},
            {'iat': now - 60, 'exp': now + 540, 'iss': str(self.config['app_id'])},
        ))
        return (body + b'.' + encode(key.sign(body, padding.PKCS1v15(), hashes.SHA256()))).decode()

    def __call__(self):
        with self._lock:
            now = int(self.clock())
            if self._token and now < self._expires - 60:
                return self._token
            self._token, self._expires = '', 0
            try:
                result = self.request('POST', '/app/installations/' + str(self.config['installation_id']) + '/access_tokens',
                                      {'repository_ids': [self.repository_id], 'permissions': dict(PERMISSIONS)}, self._jwt(now))
                if type(result) is not dict:
                    raise ValueError()
                permissions = result.get('permissions')
                if permissions not in (PERMISSIONS, {**PERMISSIONS, 'metadata': 'read'}):
                    raise ValueError()
                repos = result.get('repositories')
                if (type(repos) is not list or len(repos) != 1 or type(repos[0]) is not dict or
                        type(repos[0].get('id')) is not int or repos[0]['id'] != self.repository_id or
                        repos[0].get('private') is not True):
                    raise ValueError()
                token = result.get('token')
                if type(token) is not str or len(token) > 8192 or not re.fullmatch('[A-Za-z0-9_.-]+', token):
                    raise ValueError()
                expires = result.get('expires_at')
                if type(expires) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', expires):
                    raise ValueError()
                deadline = int(datetime.strptime(expires, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp())
                if not now + 60 < deadline <= now + 3660:
                    raise ValueError()
                self._token, self._expires = token, deadline
                return token
            except Exception:
                # Neither signing keys, app responses nor access tokens enter errors.
                raise DeliveryUnavailable() from None
