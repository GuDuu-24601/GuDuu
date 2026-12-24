# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Draft v1 execution intent encoding shared by authorization adapters and nodes.

No proof verification, network access or authority is provided by this module.
"""
import hashlib
import json


def canonical_json(value):
    def check(item):
        if item is None or isinstance(item, (str, bool)):
            return
        if type(item) is int and abs(item) <= 9007199254740991:
            return
        if isinstance(item, list):
            for child in item:
                check(child)
            return
        if isinstance(item, dict) and all(isinstance(key, str) for key in item):
            for child in item.values():
                check(child)
            return
        raise ValueError('Unsupported execution JSON value')
    try:
        check(value)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        size = len(encoded.encode('utf-8'))
    except (TypeError, RecursionError, UnicodeError):
        raise ValueError('Invalid execution JSON') from None
    if size > 16384:
        raise ValueError('Execution JSON exceeds 16384 bytes')
    return encoded


def intent_digest(namespace, organization, subject, operation, parameters, authorization_ref):
    return hashlib.sha256(canonical_json([
        namespace, organization, subject, operation, parameters, authorization_ref,
    ]).encode('utf-8')).hexdigest()
