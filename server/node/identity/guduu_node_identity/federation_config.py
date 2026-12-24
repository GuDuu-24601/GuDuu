# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-only, directional identity trust. Node discovery never creates trust."""
from dataclasses import dataclass, field, replace
import hashlib
import json
import re
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from .settings import ClientRegistration, IdentitySettings, SettingsError, _check_url, read_secret_file


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    issuer: str
    client_id: str
    secret: str = field(repr=False)
    public_key: rsa.RSAPublicKey = field(repr=False)
    allow_registration: bool = False
    rotating_keys: bool = False

    @property
    def fingerprint(self):
        public = self.public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        return hashlib.sha256(public + json.dumps([self.id, self.issuer, self.client_id, self.allow_registration, self.secret, self.rotating_keys]).encode()).hexdigest()


@dataclass(frozen=True)
class Federation:
    providers: tuple[Provider, ...] = ()
    clients: tuple[ClientRegistration, ...] = ()

    def provider(self, key):
        return next((p for p in self.providers if p.id == key), None)


def load_federation(path: str | None, settings: IdentitySettings) -> Federation:
    if path is None:
        return Federation()
    try:
        raw = json.loads(read_secret_file(path))
        if not isinstance(raw, dict) or set(raw) - {'providers', 'clients'}:
            raise ValueError()
        providers, clients = [], []
        for item in raw.get('providers', []):
            if set(item) - {'rotating_keys'} != {'id', 'name', 'issuer', 'client_id', 'client_secret_path', 'public_key_path', 'allow_registration'}:
                raise ValueError()
            secret = read_secret_file(item['client_secret_path']).strip().decode('ascii')
            key = serialization.load_pem_public_key(read_secret_file(item['public_key_path']))
            p = Provider(item['id'], item['name'], item['issuer'], item['client_id'], secret, key, item['allow_registration'], item.get('rotating_keys', False))
            if not re.fullmatch(r'[a-z][a-z0-9-]{0,31}', p.id) or not isinstance(p.name, str) or not 1 <= len(p.name) <= 64:
                raise ValueError()
            _check_url(p.issuer, 'federation issuer')
            if urlsplit(p.issuer).path or p.issuer == settings.issuer or len(p.issuer) > 255:
                raise ValueError()
            if not re.fullmatch(r'[A-Za-z0-9._-]{3,64}', p.client_id) or len(secret) < 32:
                raise ValueError()
            if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048 or type(p.allow_registration) is not bool or type(p.rotating_keys) is not bool:
                raise ValueError()
            providers.append(p)
        for item in raw.get('clients', []):
            if set(item) != {'client_id', 'client_secret_path', 'redirect_uri'}:
                raise ValueError()
            secret = read_secret_file(item['client_secret_path']).strip()
            if len(secret) < 32:
                raise ValueError()
            c = ClientRegistration(item['client_id'], hashlib.sha256(secret).digest(), (item['redirect_uri'],))
            replace(settings, client=c)  # Apply the existing exact redirect/client validation.
            if not urlsplit(item['redirect_uri']).path.startswith('/federation/callback/'):
                raise ValueError()
            clients.append(c)
        if len(providers) > 16 or len(clients) > 16:
            raise ValueError()
        if len({p.id for p in providers}) != len(providers) or len({p.issuer for p in providers}) != len(providers):
            raise ValueError()
        if len({c.client_id for c in clients} | {settings.client.client_id}) != len(clients) + 1:
            raise ValueError()
        return Federation(tuple(providers), tuple(clients))
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError):
        raise SettingsError('Invalid federation configuration') from None
