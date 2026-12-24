# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in, process-safe signing rotation anchored by the operator's fixed key.

The root signs short-lived public key sets, never login tokens in rotation mode.
Private working keys live only in an owner-only directory, not in the database.
"""
import fcntl
import json
import os
from pathlib import Path
import stat
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from joserfc import jwt
from joserfc.jwk import RSAKey

from .settings import SettingsError, read_secret_file

OVERLAP = 660
BUNDLE_TTL = 300


class SigningRotation:
    def __init__(self, directory, root, issuer, *, interval=86400):
        self.directory = Path(directory)
        self.root = RSAKey.import_key(root)
        self.issuer = issuer
        if type(interval) is not int or not 3600 <= interval <= 2592000:
            raise SettingsError('Signing rotation interval must be 1 hour to 30 days')
        self.interval = interval
        if not self.directory.is_absolute():
            raise SettingsError('Signing directory must be absolute')
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
            raise SettingsError('Signing directory must be an owner-only real directory')

    def _write(self, data):
        fd, name = tempfile.mkstemp(dir=self.directory, prefix='.rotation-')
        try:
            with os.fdopen(fd, 'w') as handle:
                json.dump(data, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self.directory / 'signing.json')
            directory = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    @staticmethod
    def _new(now):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode('ascii')
        return {'created_at': now, 'private_key': pem}

    def snapshot(self, now):
        fd = os.open(self.directory / 'rotation.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
                raise SettingsError('Unsafe signing lock')
            fcntl.flock(fd, fcntl.LOCK_EX)
            path = self.directory / 'signing.json'
            try:
                raw = read_secret_file(str(path))
            except SettingsError:
                if path.exists() or path.is_symlink():
                    raise
                raw = None
            if raw is None:
                data = {'issuer': self.issuer, 'root': self.root.thumbprint(), 'current': self._new(now), 'previous': None}
                self._write(data)
            else:
                data = json.loads(raw)
            if data['issuer'] != self.issuer or data['root'] != self.root.thumbprint():
                raise SettingsError('Signing directory belongs to a different trust anchor')
            current = data['current']
            if type(current['created_at']) is not int or current['created_at'] > now:
                raise SettingsError('Signing clock moved backwards')
            if now >= current['created_at'] + self.interval:
                data['previous'] = {'private_key': current['private_key'], 'expires_at': now + OVERLAP}
                data['current'] = self._new(now)
                self._write(data)
            elif data['previous'] and now >= data['previous']['expires_at']:
                data['previous'] = None
                self._write(data)
            key = RSAKey.import_key(data['current']['private_key'])
            keys = [key]
            if data['previous'] and now < data['previous']['expires_at']:
                keys.append(RSAKey.import_key(data['previous']['private_key']))
            public = [{**item.as_dict(private=False), 'kid': item.thumbprint(), 'alg': 'RS256', 'use': 'sig'} for item in keys]
            return key, {'keys': public}
        finally:
            os.close(fd)

    def bundle(self, now):
        _, public = self.snapshot(now)
        return jwt.encode({'alg': 'RS256', 'typ': 'guduu-signing-keys+jwt', 'kid': self.root.thumbprint()},
                          {'iss': self.issuer, 'iat': now, 'exp': now + BUNDLE_TTL, 'jwks': public}, self.root)
