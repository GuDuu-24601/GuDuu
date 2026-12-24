# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded, encrypted task transition journal; never dispatches or retries work.

The journal lives inside the existing job document and is committed with that
job's state. Legacy jobs start recording on their next mutation; reads do not
fabricate historical transitions. A reset explicitly reports a retention gap.
"""

LIMIT = 128


def status_code(state, data):
    if data.get('terminal_stop_unknown') or (state == 'stopped' and data.get('terminal_stop_unknown') is not False):
        return 'stop_unknown'
    if state == 'uncertain':
        return 'uncertain'
    if state == 'budget' and data.get('budget_quote'):
        return 'budget_confirmation'
    if state in {'ready', 'running'} and data.get('auth_wait'):
        return 'waiting_auth'
    return 'continuing' if state == 'ready' else state


def append(data, previous, state, task, revision, now):
    """Caller holds the job lock; only the committed prior journal is trusted."""
    prior = (previous or {}).get('state_events', {})
    events = list(prior.get('items', []))
    sequence = prior.get('sequence', 0) + 1
    steps = data.get('steps', [])
    event = dict(sequence=sequence, task=task, revision=revision, at=now,
                 state=state, code=status_code(state, data),
                 completed_steps=len(steps), phase=data.get('phase', 'act'))
    if data.get('waiting'):
        event['waiting'] = {k: data['waiting'][k] for k in ('id', 'kind', 'expires_at')}
    # No command text, credentials, model output, or private context in events.
    events.append(event)
    data['state_events'] = dict(sequence=sequence, items=events[-LIMIT:])


def projection(row, data, state, available=True):
    journal = data.get('state_events', {})
    items = journal.get('items', [])
    sequence = journal.get('sequence', 0)
    code = status_code(state, data)
    if state in {'ready', 'running'} and not available and code in {'continuing', 'running'}:
        code = 'service_unavailable'
    return dict(version=1, task=row['id'], revision=row['version'],
                sequence=sequence, first=items[0]['sequence'] if items else 0,
                updated_at=row['updated_at'], code=code,
                reset=True, events=items)


def since(result, task=None, sequence=None):
    """Filter events from the same authorized snapshot, never re-read another job."""
    execution = result.get('execution')
    if not execution or not execution.get('observation'):
        return result
    observation = execution['observation']
    valid = (task == observation['task'] and sequence is not None and
             max(0, observation['first'] - 1) <= sequence <= observation['sequence'])
    observation['reset'] = not valid
    if valid:
        observation['events'] = [e for e in observation['events'] if e['sequence'] > sequence]
    return result
