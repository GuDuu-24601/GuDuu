# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolve approved search inputs from immutable, same-goal capability receipts.

Provider text is a search value, never a command, destination or instruction.
Resolution does not call a provider or repeat an earlier step.
"""
import copy
import hashlib
import json

from guduu_personal.goals import goal_operations


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def latest_receipt(step, run_id, result):
    """Only the last record for this exact attempt can attest to its current output."""
    receipt = next((e for e in reversed(step.get('execution_evidence', []))
                    if e.get('run') == run_id), {})
    if (receipt.get('source') != 'capability_receipt'
            or receipt.get('digest') != digest(result)):
        raise ValueError('INPUT_RESULT_CHANGED')
    return receipt


def validate_source(operation, field, ref, source):
    required = {'notion.page': ('page_id', 'notion.search'),
                'slack.history': ('channel', 'slack.list')}.get(operation['name'])
    leaf='id'
    if operation['name'] in ('github.browse','github.search') and field=='repository':
        required=('repository','github.repositories');leaf='name'
    if not required:
        return
    path = ref['path']
    if (field != required[0] or (source or {}).get('name') != required[1]
            or len(path) != 3 or path[0] != 'items' or type(path[1]) is not int
            or path[2] != leaf):
        raise ValueError('INPUT_DEPENDENCY_REQUIRED')


def validate_plan(goal):
    steps = {s['id']: s for s in goal.get('milestones', [])}
    for step in steps.values():
        for field, ref in (step.get('operation') or {}).get('inputs', {}).items():
            dependencies = step.get('depends_on', [])
            if ref['dependency'] >= len(dependencies):
                raise ValueError('INPUT_DEPENDENCY_REQUIRED')
            source = steps.get(dependencies[ref['dependency']])
            if not source or not goal_operations.valid(source.get('operation')):
                raise ValueError('INPUT_DEPENDENCY_REQUIRED')
            validate_source(step['operation'], field, ref, source['operation'])


def resolve(app, c, actor, goal_id, goal, grant_id, step, seen=()):
    if step['id'] in seen or len(seen) >= 20:
        raise ValueError('INPUT_DEPENDENCY_REQUIRED')
    seen = (*seen, step['id'])
    operation = copy.deepcopy(step['operation'])
    inputs = operation.pop('inputs', {})
    receipts = []
    for field, ref in sorted(inputs.items()):
        dependencies = step.get('depends_on', [])
        if ref['dependency'] >= len(dependencies):
            raise ValueError('INPUT_DEPENDENCY_REQUIRED')
        source_id = dependencies[ref['dependency']]
        source = next((s for s in goal['milestones'] if s['id'] == source_id), None)
        validate_source(operation, field, ref, (source or {}).get('operation'))
        evidence = (source or {}).get('completion_evidence', {})
        if not source or not source['completed'] or evidence.get('source') not in (
                'approved_operation_predicate', 'user_capability_review'):
            raise ValueError('INPUT_RESULT_UNAVAILABLE')
        run = c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND goal=? AND step=? AND id=? AND grant_id=?',
                        (actor, goal_id, source_id, evidence.get('run', ''), grant_id)).fetchone()
        if not run or run['state'] != 'succeeded':
            raise ValueError('INPUT_RESULT_UNAVAILABLE')
        data = app.unseal(actor, 'goal-run:' + run['id'], run['document'])
        if data['operation'] != source.get('operation'):
            raise ValueError('INPUT_RESULT_CHANGED')
        if data['operation'].get('inputs'):
            upstream, provenance = resolve(app, c, actor, goal_id, goal, grant_id, source, seen)
            if upstream != data.get('resolved_operation') or provenance != data.get('input_receipts'):
                raise ValueError('INPUT_RESULT_CHANGED')
        result = data.get('result', {})
        receipt = latest_receipt(source, run['id'], result)
        expected = 'awaiting_review' if evidence['source'] == 'user_capability_review' else 'succeeded'
        if receipt.get('state') != expected or result.get('status') != 'ready':
            raise ValueError('INPUT_RESULT_CHANGED')
        fingerprint = receipt['digest']
        try:
            if goal_operations.binding(app, actor, data['operation']) != data['binding']:
                raise ValueError('INPUT_PERMISSION_CHANGED')
        except Exception:
            raise ValueError('INPUT_PERMISSION_CHANGED') from None
        value = result
        for key in ref['path']:
            if type(key) is str and type(value) is dict and key in value:
                value = value[key]
            elif type(key) is int and type(value) is list and 0 <= key < len(value):
                value = value[key]
            else:
                raise ValueError('INPUT_VALUE_UNAVAILABLE')
        if type(value) is not str or not value.strip():
            raise ValueError('INPUT_VALUE_UNAVAILABLE')
        operation['arguments'][field] = value
        receipts.append(dict(field=field, step=source_id, run=run['id'], digest=fingerprint,
                             path=ref['path'], partial=bool(result.get('partial'))))
    if not goal_operations.valid(operation):
        raise ValueError('INPUT_VALUE_INVALID')
    return operation, receipts
