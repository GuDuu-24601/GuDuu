# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Unsigned v1 identity-binding intent encoding, never an authorization decision.

Adapters must independently verify identities, proof of control, current context,
expiry, record revision and atomic nonce consumption. No I/O or signing occurs.
"""
import hashlib
import json
import re
from importlib.resources import files

from .execution import canonical_json


_SCHEMA = json.loads(files('guduu_contracts').joinpath('identity-binding.schema.json').read_text())
MAX_INTENT_LIFETIME = 600


def binding_payload(intent):
    """Return domain-separated bytes for an exact, structurally valid intent.

    This checks address syntax only, not checksum or key ownership. Even a valid
    payload may be expired, replayed or unauthorized; callers must not trust it.
    """
    if type(intent) is not dict or set(intent) != set(_SCHEMA['required']):
        raise ValueError('Invalid identity binding fields')
    for name, rules in _SCHEMA['properties'].items():
        value = intent[name]
        if 'const' in rules and value != rules['const']:
            raise ValueError('Invalid identity binding protocol')
        if 'enum' in rules and value not in rules['enum']:
            raise ValueError('Invalid identity binding action')
        if rules.get('type') == 'integer':
            if type(value) is not int or not rules['minimum'] <= value <= rules['maximum']:
                raise ValueError('Invalid identity binding number')
        if rules.get('type') == 'string':
            if (type(value) is not str or
                    not rules.get('minLength', 0) <= len(value) <= rules.get('maxLength', 256) or
                    not re.fullmatch(rules['pattern'], value)):
                raise ValueError('Invalid identity binding identifier')
    if not 0 < intent['expires_at'] - intent['issued_at'] <= MAX_INTENT_LIFETIME:
        raise ValueError('Invalid identity binding lifetime')
    if intent['action'] == 'unlink' and intent['expected_revision'] == 0:
        raise ValueError('Unlink requires an existing binding revision')
    return canonical_json(intent).encode('utf-8')


def binding_digest(intent):
    """Identify the full intent; a digest carries no authority by itself."""
    return hashlib.sha256(binding_payload(intent)).hexdigest()
