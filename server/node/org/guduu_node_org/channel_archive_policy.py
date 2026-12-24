# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Room-v11 archive policy; no credentials, database or network effects."""
import copy
from .service import OrgError

LIMIT = 2**53 - 1
SCALARS = ('ban', 'events_default', 'invite', 'kick', 'redact', 'state_default', 'users_default')


def archive_power(power, actor):
    if not isinstance(power, dict):
        raise OrgError('ARCHIVE_SCOPE', 409)
    def number(value):
        if type(value) is not int or abs(value) > LIMIT:
            raise OrgError('ARCHIVE_SCOPE', 409)
        return value
    for key in SCALARS:
        if key in power:
            number(power[key])
    for key in ('users', 'events', 'notifications'):
        values = power.get(key, {})
        if not isinstance(values, dict) or any(not isinstance(k, str) or not k for k in values):
            raise OrgError('ARCHIVE_SCOPE', 409)
        for value in values.values():
            number(value)
    level = power.get('users', {}).get(actor, power.get('users_default', 0))
    threshold = max(50, power.get('events', {}).get('m.room.power_levels', power.get('state_default', 50)))
    if level < max(100, threshold) or power.get('users_default', 0) >= threshold:
        raise OrgError('FORBIDDEN', 403)
    result = copy.deepcopy(power)
    # Explicit event overrides beat both defaults, including encrypted messages,
    # reactions, redactions and application-specific event types.
    result['events_default'] = max(power.get('events_default', 0), threshold)
    result['state_default'] = max(power.get('state_default', 50), threshold)
    if 'events' in power:
        result['events'] = {key: max(value, threshold) for key, value in power['events'].items()}
    return result
