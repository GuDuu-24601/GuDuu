# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit standalone-node policy; never silently switches existing deployments."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

MODE = os.environ.get('PERSONAL_NODE_MODE', 'selfhost')
if MODE not in ('managed', 'selfhost'):
    raise RuntimeError('Invalid PERSONAL_NODE_MODE')
SELF_HOSTED = MODE == 'selfhost'
if SELF_HOSTED and any(os.environ.get(name) == '1' for name in (
        'PERSONAL_UNIFIED_USAGE', 'PERSONAL_SUBSCRIPTIONS', 'PERSONAL_STRIPE_ENABLED',
        'PERSONAL_MODEL_CONTROLS', 'PERSONAL_FREE_ALLOWANCE', 'PERSONAL_WEEKLY_USAGE')):
    raise RuntimeError('Self-host mode cannot enable official platform funding')


def providers(defaults):
    """Only an operator-owned file may add destinations; chat requests cannot."""
    filename = os.environ.get('PERSONAL_PROVIDER_CONFIG')
    if not filename:
        return dict(defaults)
    value = json.loads(Path(filename).read_text())
    if not isinstance(value, dict) or not value or len(value) > 20:
        raise RuntimeError('Invalid provider configuration')
    for name, endpoint in value.items():
        if not isinstance(name, str) or not name.isidentifier() or not isinstance(endpoint, str):
            raise RuntimeError('Invalid provider configuration')
        url = urlsplit(endpoint)
        if (url.scheme != 'https' or not url.hostname or url.username or url.password
                or url.query or url.fragment or endpoint.endswith('/') or any(c.isspace() for c in endpoint)):
            raise RuntimeError('Invalid provider endpoint')
    return value


def custom_settings(body, current, available):
    expected = {'action', 'revision', 'enabled', 'source', 'provider', 'model', 'key'}
    if set(body) != expected or body.get('source') != 'custom' or type(body.get('enabled')) is not bool:
        raise ValueError('INVALID_SETTINGS')
    provider, model, key = body.get('provider'), body.get('model'), body.get('key')
    if (not isinstance(provider, str) or provider not in available or not isinstance(model, str)
            or not 1 <= len(model.strip()) <= 200 or any(ord(c) < 32 for c in model)
            or not isinstance(key, str) or len(key) > 8192 or any(ord(c) < 32 for c in key)):
        raise ValueError('INVALID_SETTINGS')
    # Empty keys may reuse only an unchanged provider and its unchanged destination.
    endpoint = available[provider]
    if not key:
        if current.get('provider') != provider or current.get('provider_endpoint') != endpoint:
            raise ValueError('PROVIDER_KEY_REQUIRED')
        key = current.get('key', '')
    if body['enabled'] and not key:
        raise ValueError('PROVIDER_KEY_REQUIRED')
    return dict(source='custom', enabled=body['enabled'], provider=provider,
                provider_endpoint=endpoint, model=model.strip(), key=key)
