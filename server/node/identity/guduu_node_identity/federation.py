# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixed-endpoint, bounded OIDC code exchange; no remote token is retained."""
from dataclasses import dataclass
import base64
import http.client
import json
import ssl
from urllib.parse import urlencode, urlsplit

from joserfc import jwt
from joserfc.jwk import RSAKey


@dataclass(frozen=True)
class VerifiedIdentity:
    subject: str
    display_name: str
    auth_time: int = 0


def exchange(provider, code, verifier, callback):
    origin = urlsplit(provider.issuer)
    cls = http.client.HTTPSConnection if origin.scheme == 'https' else http.client.HTTPConnection
    options = {'timeout': 8}
    if origin.scheme == 'https':
        options['context'] = ssl.create_default_context()
    connection = cls(origin.hostname, origin.port, **options)
    try:
        body = urlencode({'grant_type': 'authorization_code', 'code': code, 'code_verifier': verifier, 'redirect_uri': callback})
        # OAuth Basic uses form-encoded client credentials before base64.
        from urllib.parse import quote_plus
        auth = base64.b64encode(f'{quote_plus(provider.client_id)}:{quote_plus(provider.secret)}'.encode()).decode()
        connection.request('POST', '/oauth2/token', body, {'Authorization': f'Basic {auth}', 'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'})
        response = connection.getresponse()
        if response.status != 200 or response.getheader('Content-Type', '').split(';')[0] != 'application/json':
            raise ValueError('exchange failed')
        # Single bounded read; redirects and environment proxies are never followed.
        raw = response.read(32769)
        if len(raw) > 32768:
            raise ValueError('response too large')
        token = json.loads(raw).get('id_token')
        if not isinstance(token, str) or not 1 <= len(token) <= 16384:
            raise ValueError('missing ID token')
        return token
    finally:
        connection.close()


def verify(provider, encoded, nonce, now, *, reuse_session=False):
    if not isinstance(encoded, str) or len(encoded) > 16384:
        raise ValueError('invalid token')
    key = rotating_public_key(provider, encoded, now) if provider.rotating_keys else RSAKey.import_key(provider.public_key)
    token = jwt.decode(encoded, key, algorithms=['RS256'])
    claims = token.claims
    if token.header.get('alg') != 'RS256' or any(k in token.header for k in ('jku', 'jwk', 'x5u', 'crit')):
        raise ValueError('unsupported header')
    if claims.get('iss') != provider.issuer or claims.get('nonce') != nonce:
        raise ValueError('issuer/nonce mismatch')
    audience = claims.get('aud')
    if audience != provider.client_id and audience != [provider.client_id]:
        raise ValueError('audience mismatch')
    if 'azp' in claims and claims['azp'] != provider.client_id:
        raise ValueError('authorized party mismatch')
    if any(type(claims.get(k)) is not int for k in ('iat', 'exp', 'auth_time')):
        raise ValueError('invalid times')
    if not now - 600 <= claims['iat'] <= now + 30 or not now < claims['exp'] <= claims['iat'] + 600:
        raise ValueError('expired/future token')
    max_auth_age = 43200 if reuse_session else 600
    if not max(0, now - max_auth_age) <= claims['auth_time'] <= now + 30 or ('nbf' in claims and (type(claims['nbf']) is not int or claims['nbf'] > now)):
        raise ValueError('invalid authentication time')
    subject = claims.get('sub')
    if not isinstance(subject, str) or not 1 <= len(subject) <= 255 or not subject.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in subject):
        raise ValueError('invalid subject')
    name = claims.get("name", "")
    if not isinstance(name, str) or len(name) > 64 or any(ord(c) < 32 for c in name):
        name = ""
    return VerifiedIdentity(subject, name, claims["auth_time"])


def fetch_key_bundle(provider):
    """Only the operator-pinned issuer; no redirects, proxies or token header URLs."""
    origin = urlsplit(provider.issuer)
    cls = http.client.HTTPSConnection if origin.scheme == 'https' else http.client.HTTPConnection
    options = {'timeout': 8}
    if origin.scheme == 'https':
        options['context'] = ssl.create_default_context()
    connection = cls(origin.hostname, origin.port, **options)
    try:
        connection.request('GET', '/oauth2/signing-keys', headers={'Accept': 'application/json'})
        response = connection.getresponse()
        if response.status != 200 or response.getheader('Content-Type', '').split(';')[0] != 'application/json':
            raise ValueError('signing keys unavailable')
        raw = response.read(16385)
        if len(raw) > 16384:
            raise ValueError('signing keys too large')
        return json.loads(raw)['bundle']
    finally:
        connection.close()


def verified_signing_keys(provider, now):
    """Validate the whole public bundle against the pinned root (also used by monitoring)."""
    bundle = fetch_key_bundle(provider)
    if not isinstance(bundle, str) or len(bundle) > 12288:
        raise ValueError('invalid key bundle')
    verified = jwt.decode(bundle, RSAKey.import_key(provider.public_key), algorithms=['RS256'])
    claims = verified.claims
    if (verified.header.get('typ') != 'guduu-signing-keys+jwt' or
            any(k in verified.header for k in ('jku', 'jwk', 'x5u', 'crit')) or
            claims.get('iss') != provider.issuer or
            any(type(claims.get(k)) is not int for k in ('iat', 'exp')) or
            not now - 300 <= claims['iat'] <= now + 30 or
            not now < claims['exp'] <= claims['iat'] + 300):
        raise ValueError('invalid key bundle claims')
    keys = claims.get('jwks', {}).get('keys')
    if not isinstance(keys, list) or not 1 <= len(keys) <= 2:
        raise ValueError('invalid signing keys')
    verified_keys = []
    for item in keys:
        if (not isinstance(item, dict) or set(item) - {'kty', 'n', 'e', 'kid', 'alg', 'use'} or
                item.get('kty') != 'RSA' or item.get('alg') != 'RS256' or item.get('use') != 'sig'):
            raise ValueError('invalid signing key')
        key = RSAKey.import_key(item)
        if key.thumbprint() != item.get('kid') or key.public_key.key_size < 2048:
            raise ValueError('invalid signing key identifier')
        verified_keys.append(key)
    if len({key.thumbprint() for key in verified_keys}) != len(verified_keys):
        raise ValueError('duplicate signing key')
    return verified_keys


def rotating_public_key(provider, encoded, now):
    keys = verified_signing_keys(provider, now)
    # This untrusted header only selects a key authenticated above.
    header = json.loads(base64.urlsafe_b64decode(encoded.split('.')[0] + '==='))
    matches = [key for key in keys if key.thumbprint() == header.get('kid')]
    if len(matches) != 1:
        raise ValueError('unknown signing key')
    return matches[0]
