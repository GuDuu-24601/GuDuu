# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared model classification; no account data or metering dependency."""
POLICY = 'fable-gcp-20261106-v1'
POOLS = ('general', 'opus', 'fable')
FABLE_MODELS = frozenset(('claude-fable-5', 'claude-fable-5-1'))


def pool(model):
    model = model.removeprefix('google/').split('@')[0]
    if model.startswith('claude-fable-'):
        return 'fable'
    if model.startswith('claude-opus-'):
        return 'opus'
    return 'general'
