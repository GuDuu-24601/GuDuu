# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Validate the saved dependency chain without re-running tools or retaining payloads."""
import hashlib
import json
from guduu_personal.goals import goal_operations, goal_step_inputs


def run_id(actor, grant, step):
    return hashlib.sha256((actor + grant + step).encode()).hexdigest()[:32]


def record_receipt(step, ident, state, result, now):
    receipt = dict(source='capability_receipt', run=ident, state=state,
                   digest=goal_step_inputs.digest(result), at=now)
    step['execution_evidence'] = (step.get('execution_evidence', []) + [receipt])[-20:]


def matches(app, run, work):
    return bool(run and all(run[k] == work[k] for k in ('actor','goal','step','grant_id','id'))
                and app.unseal(work['actor'], 'goal-run:' + run['id'], run['document']) == work['data'])


def check_receipt(app, c, actor, goal_id, goal, step, run, data):
    op = step['operation']
    result = data.get('result') or {}
    receipt = goal_step_inputs.latest_receipt(step, run['id'], result)
    if data['operation'] != op or run_id(actor, run['grant_id'], step['id']) != run['id']:
        raise ValueError('INPUT_RESULT_CHANGED')
    if op['name'] == 'runtime.wait' and result.get('status') == 'ready':
        if result.get('wake_at') != data.get('wake_at') or run['updated'] < data['wake_at']:
            raise ValueError('INPUT_RESULT_CHANGED')
    if op['name'].startswith('cloud.'):
        from guduu_personal.goals import task_lifecycle
        # Revalidate local workspace state here. Live membership needs a network call
        # and is checked outside this transaction at dispatch and payload readback.
        workspace = next((w for w in app.account(c, actor).get('coding_workspaces', [])
                          if w['id'] == op['arguments']['workspace']), None)
        if not workspace or workspace.get('paused_at_event'):
            raise ValueError('INPUT_PERMISSION_CHANGED')
        try:
            saved = json.loads(data['binding'])
            if (saved['workspace'] != workspace['id'] or saved['room'] != workspace['room']
                    or saved['commit'] != workspace['commit']
                    or task_lifecycle.current(c, actor, workspace['room'])['state'] != 'active'):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ValueError('INPUT_PERMISSION_CHANGED') from None
        if result.get('status') == 'ready' and (
                result.get('job') != op['arguments'].get('job', run['id'])
                or type(result.get('exit_code')) is not int or result['exit_code'] != 0):
            raise ValueError('INPUT_RESULT_CHANGED')
    else:
        try:
            if goal_operations.binding(app, actor, op) != data['binding']:
                raise ValueError
        except Exception:
            raise ValueError('INPUT_PERMISSION_CHANGED') from None
    resolved, inputs = goal_step_inputs.resolve(app, c, actor, goal_id, goal, run['grant_id'], step)
    if resolved != data.get('resolved_operation', op) or inputs != data.get('input_receipts', []):
        raise ValueError('INPUT_RESULT_CHANGED')
    return receipt


def verify(app, c, actor, goal_id, goal, grant, approved, required=None, *, investigation=False):
    """Walk the approved DAG in plan order. Only verify ancestors for partial progress."""
    steps = goal['milestones']
    needed = set(required) if required is not None else {s['id'] for s in steps}
    for step in reversed(steps):
        if step['id'] in needed:
            needed.update(step.get('depends_on', []))
    verified = {}
    reads = []
    for step in steps:
        key = step['id']
        if key not in needed:
            continue
        if not step['completed'] or not set(step.get('depends_on', [])) <= verified.keys():
            raise ValueError('INPUT_RESULT_UNAVAILABLE')
        evidence = step.get('completion_evidence') or {}
        source = evidence.get('source')
        if not step.get('operation'):
            if source not in ('user', 'user_result_review', 'user_toggle'):
                raise ValueError('INPUT_RESULT_UNAVAILABLE')
            if source == 'user_result_review':
                from guduu_personal.goals import goal_execution
                goal_execution.reviewed_files(app, c, actor, goal_id, step)
            if source == 'user' and c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',
                                              (actor, evidence.get('thread'))).fetchone():
                raise ValueError('INPUT_RESULT_UNAVAILABLE')
            verified[key] = dict(step=key, source=source, digest=goal_step_inputs.digest(evidence))
            continue
        expected = approved.get('carried', {}).get(key, run_id(actor, grant, key))
        if source not in ('approved_operation_predicate','user_capability_review') or evidence.get('run') != expected:
            raise ValueError('INPUT_RESULT_UNAVAILABLE')
        run = c.execute("SELECT * FROM personal_goal_runs WHERE actor=? AND goal=? AND step=? AND id=? AND state='succeeded'",
                        (actor, goal_id, key, expected)).fetchone()
        if not run or (key not in approved.get('carried', {}) and run['grant_id'] != grant):
            raise ValueError('INPUT_RESULT_UNAVAILABLE')
        data = app.unseal(actor, 'goal-run:' + expected, run['document'])
        if key not in approved.get('carried', {}) and (
                data['plan'] != approved['plan']
                or data['binding'] != approved['bindings'].get(key)):
            raise ValueError('INPUT_RESULT_CHANGED')
        receipt = check_receipt(app, c, actor, goal_id, goal, step, run, data)
        result = data['result']
        if result.get('status') != 'ready':
            raise ValueError('INPUT_RESULT_UNAVAILABLE')
        if source == 'approved_operation_predicate' and (
                receipt['state'] != 'succeeded' or result.get('partial')
                or evidence.get('predicate') != data['operation']['acceptance']
                or evidence.get('predicate') == 'review'):
            raise ValueError('INPUT_RESULT_CHANGED')
        if source == 'user_capability_review' and receipt['state'] != 'awaiting_review':
            raise ValueError('INPUT_RESULT_CHANGED')
        if investigation:
            # Investigation grants require fresh reads under this grant, even
            # when a prior result is acceptable for ordinary goal completion.
            op = data.get('resolved_operation', data['operation'])
            if (run['grant_id'] != grant or op['name'] != data['operation']['name']
                    or goal_operations.CATALOG[op['name']]['predicate'] != 'read_ready'
                    or goal_operations.binding(app, actor, op) != data['binding']):
                raise ValueError('connection_changed')
            reads.append(dict(id=expected, step=step['title'], operation=op['name'], result=result))
        verified[key] = dict(step=key, source=source, run=expected, digest=receipt['digest'])
    if needed != verified.keys() or (required is None and not verified):
        raise ValueError('INPUT_RESULT_UNAVAILABLE')
    if investigation:
        if required is not None or len(reads) != len(steps):
            raise ValueError('reads_incomplete')
        return reads
    return list(verified.values())
