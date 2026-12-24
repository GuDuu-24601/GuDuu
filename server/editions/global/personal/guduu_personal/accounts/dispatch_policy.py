# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional inference is operator policy, never a side effect of accounting."""
import os

FEATURES = frozenset({
    'plain_chat', 'room_memory', 'amplifier', 'channel_replies', 'task_memory', 'composer', 'next_prompt', 'missing_prompt', 'images',
    'revision', 'local_coding', 'premium_terminal', 'background', 'tools', 'cli',
})


def configured():
    """Read once at startup. An invalid list must not grant partial access."""
    names = frozenset(os.environ.get('PERSONAL_OPTIONAL_DISPATCH', '').split(','))
    return names if names <= FEATURES else frozenset()


def permits(service, feature):
    # An explicit grant never substitutes for a meter, consent or a budget.
    return (feature in FEATURES and feature in getattr(service, 'OPTIONAL_DISPATCH', ())
            and service.WEEKLY_USAGE)
