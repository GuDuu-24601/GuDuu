# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Channel permission epochs; no private memory or cross-room state is consulted."""
import hashlib
import json


STATE_TYPES = frozenset({
    'm.room.create', 'm.room.member', 'm.room.power_levels',
    'm.room.join_rules', 'm.room.history_visibility', 'm.room.encryption',
    'm.space.parent', 'co.guduu.channel_expiry.v1',
    'co.guduu.conversation_expiry.v1',
})


def epoch(room, events):
    rows = []
    seen = set()
    for event in events:
        kind = event.get('type')
        if kind not in STATE_TYPES:
            continue
        key = event.get('state_key')
        identifier = event.get('event_id')
        if not isinstance(key, str) or not isinstance(identifier, str) or not identifier:
            raise ValueError('CHANNEL_SCOPE_UNAVAILABLE')
        if (kind, key) in seen:
            raise ValueError('CHANNEL_SCOPE_UNAVAILABLE')
        seen.add((kind, key))
        rows.append((kind, key, identifier, event.get('content', {})))
    if not rows:
        raise ValueError('CHANNEL_SCOPE_UNAVAILABLE')
    # Membership event IDs invalidate history even after leave/rejoin with the same users.
    raw = json.dumps({'room': room, 'state': sorted(rows, key=lambda row: row[:2])},
                     sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def require_same(room, events, expected):
    if epoch(room, events) != expected:
        raise ValueError('CHANNEL_SCOPE_CHANGED')
