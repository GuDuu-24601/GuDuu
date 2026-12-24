# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The model provider a self-hosted node's operator configured for every account.

Owner decision (2026-12-24): on a self-hosted node the API is chosen when the node is
installed or later on its setup page, never in the App. Accounts without their own
legacy custom settings use this node provider. The key is sealed with the node's data
key, never returned, and only the operator's setup page can change it.
"""
import hashlib
import ipaddress
import json
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit

NAME = 'node'
FILE = 'node-provider.json'
AAD = ('node', 'node-provider')
# Sent as the bearer when a local server needs no key (for example Ollama). Never a secret.
NO_KEY = 'no-key'
PRESETS = (
    ('openai', 'OpenAI', 'https://api.openai.com/v1'),
    ('ollama', 'Ollama', 'http://host.docker.internal:11434/v1'),
)
_cache = {}
_lock = threading.Lock()


def endpoint(value):
    """A normalized OpenAI-compatible base URL, or ValueError.

    HTTPS anywhere; plain HTTP only to this machine or a private network, where an
    operator's own model server usually runs without a certificate."""
    if not isinstance(value, str) or len(value) > 300 or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError('INVALID_ENDPOINT')
    value = value.rstrip('/')
    url = urlsplit(value)
    if (url.scheme not in ('https', 'http') or not url.hostname or url.username or url.password
            or url.query or url.fragment):
        raise ValueError('INVALID_ENDPOINT')
    try:
        url.port
    except ValueError:
        raise ValueError('INVALID_ENDPOINT') from None
    if url.scheme == 'http' and not private_host(url.hostname):
        raise ValueError('HTTPS_REQUIRED')
    return value


def private_host(host):
    if host in ('localhost', 'host.docker.internal') or host.endswith('.local'):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback


def validate(body, current):
    """Operator input to a stored configuration. An empty key keeps the current key only
    while the endpoint is unchanged, so a key never follows a different destination."""
    if not isinstance(body, dict):
        raise ValueError('INVALID_SETTINGS')
    url = endpoint(body.get('endpoint'))
    model, key = body.get('model'), body.get('key', '')
    if (not isinstance(model, str) or not 1 <= len(model.strip()) <= 200
            or any(ord(c) < 32 for c in model) or not isinstance(key, str) or len(key) > 8192
            or any(ord(c) < 32 for c in key)):
        raise ValueError('INVALID_SETTINGS')
    key = key.strip()
    if not key and current and current.get('endpoint') == url:
        key = current.get('key', '')
    return {'endpoint': url, 'model': model.strip(), 'key': key}


def path(root):
    return Path(root) / FILE


def load(host):
    """The configuration, or None. Cached by file identity; any change is read again."""
    file = path(host.ROOT)
    try:
        stat = file.stat()
    except FileNotFoundError:
        return None
    marker = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
    with _lock:
        if _cache.get('marker') == marker:
            return _cache['value']
    value = host.unseal(*AAD, json.loads(file.read_text())['sealed'])
    with _lock:
        _cache.update(marker=marker, value=value)
    return value


def store(host, value):
    file = path(host.ROOT)
    temporary = file.with_name(file.name + '.new')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        json.dump({'version': 1, 'sealed': host.seal(*AAD, value)}, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, file)


def summary(value):
    """What the setup page may show: never the key."""
    if not value:
        return {'configured': False}
    return {'configured': True, 'endpoint': value['endpoint'], 'model': value['model'],
            'key': bool(value.get('key'))}


def revision(value):
    material = json.dumps([value['endpoint'], value['model'], value.get('key', '')])
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def inherits(account):
    """Accounts with their own legacy custom provider keep it; everyone else uses the node."""
    return account.get('provider') == NAME or not account.get('key')


def apply(host, account):
    """Point an inheriting account at the node provider. Returns True when the stored
    account changed. A new node provider starts a new conversation context, exactly as a
    provider change in the account settings does."""
    if not inherits(account):
        return False
    value = load(host)
    before = {k: account.get(k) for k in ('provider', 'provider_endpoint', 'model', 'key', 'enabled')}
    if not value:
        account.update(provider=NAME, provider_endpoint='', model='', key='', enabled=False)
        return before != {k: account.get(k) for k in before}
    account.update(source='custom', provider=NAME, provider_endpoint=value['endpoint'],
                   model=value['model'], key=value.get('key') or NO_KEY, enabled=True)
    changed = before != {k: account.get(k) for k in before}
    current = revision(value)
    if account.get('node_provider_revision') != current:
        if account.get('node_provider_revision') is not None or changed:
            account.update(thread=host.uuid.uuid4().hex, revision=host.uuid.uuid4().hex)
        account['node_provider_revision'] = current
        changed = True
    return changed


def endpoint_for(host, provider):
    """The destination an account's provider name currently means on this node."""
    if provider == NAME:
        value = load(host)
        return value['endpoint'] if value else None
    return host.PROVIDERS.get(provider)
