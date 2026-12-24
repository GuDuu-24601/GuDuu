# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixed terminal wire schema; formatting never grants execution permission."""
from copy import deepcopy

FORMAT = 'terminal-decision-v1'
SUPPORTED_MODELS = frozenset(('claude-opus-5-5',))
SCHEMA = {
    'type': 'object',
    'properties': {
        'action': {'type': 'string', 'enum': ['command', 'finish', 'ask', 'reply']},
        'title': {'type': 'string'},
        'command': {'type': 'string'},
        'reply': {'type': 'string'},
        'plan': {'type': 'array', 'items': {'type': 'string'}},
        'notes': {'type': 'string'},
    },
    'required': ['action', 'title', 'command', 'reply', 'plan', 'notes'],
    'additionalProperties': False,
}


def output_format(identifier, model):
    if type(identifier) is not str or identifier != FORMAT:
        raise ValueError('TERMINAL_FORMAT_UNSUPPORTED')
    if type(model) is not str or model not in SUPPORTED_MODELS:
        raise ValueError('TERMINAL_FORMAT_MODEL_UNSUPPORTED')
    return {'type': 'json_schema', 'schema': deepcopy(SCHEMA)}
