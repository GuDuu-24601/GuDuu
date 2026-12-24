# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded human-edited plan data. Confirmation is not tool authorization."""
import hashlib
import json
from .service import OrgError


def validate(value, clean):
    if (type(value) is not dict or set(value) != {'summary', 'steps', 'questions'} or
            type(value['steps']) is not list or not 1 <= len(value['steps']) <= 8 or
            type(value['questions']) is not list or len(value['questions']) > 5):
        raise OrgError('INVALID_REQUEST')
    steps = []
    for step in value['steps']:
        if type(step) is not dict or set(step) != {'title', 'output'}:
            raise OrgError('INVALID_REQUEST')
        steps.append({'title': clean(step['title'], 200), 'output': clean(step['output'], 1000)})
    return {'summary': clean(value['summary'], 1000), 'steps': steps,
            'questions': [clean(q, 1000) for q in value['questions']]}


def digest(definition, bindings, plan):
    data = [{k: definition[k] for k in ('goal', 'acceptance', 'owner', 'reviewer')}, bindings,
            {k: plan[k] for k in ('version', 'number', 'source_revision', 'summary', 'steps', 'questions')}]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
