# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Platform request IDs are distinct from durable channel receipt/send IDs."""
import hashlib
import json


def model_request_id(actor, purpose, task):
    if purpose not in ('channel-mention', 'channel-auto', 'task-memory', 'skill_selection'):
        raise ValueError('INVALID_PURPOSE')
    if not all(isinstance(value, str) and value for value in (actor, task)):
        raise ValueError('INVALID_REQUEST_SCOPE')
    value = json.dumps(['personal-channel-model-v1', actor, purpose, task], separators=(',', ':'))
    # The gateway requires exactly 32 lowercase hex characters. Actor scoping also
    # avoids collisions when different owners' AIs answer the same room event.
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def request_id(room, event):
    return 'channel-' + hashlib.sha256((room + '\0' + event).encode()).hexdigest()
