# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in stable localization keys; legacy error codes remain authoritative."""
KEYS = {
    'INVALID_REQUEST': 'request.invalid',
    'INVALID_SETTINGS': 'settings.invalid',
    'LOGIN_REQUIRED': 'session.refresh',
    'FORBIDDEN': 'access.denied',
    'CHANGED': 'state.changed',
    'NOT_READY': 'operation.pending',
    'NOT_FOUND': 'resource.missing',
    'MEMORY_CONFLICT': 'memory.conflict',
    'MEMORY_DUPLICATE': 'memory.duplicate',
    'MEMORY_EXPIRED': 'memory.expired',
    'SERVICE_UNAVAILABLE': 'service.unavailable',
    'PLATFORM_UNAVAILABLE': 'service.unavailable',
}


def payload(code, negotiated=False):
    value = {'error': code}
    if negotiated and code in KEYS:
        value.update(error_key=KEYS[code], error_format='keys-v1')
    return value
