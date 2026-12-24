# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Confirm a saved single-step timer draft without rerunning its planner."""
import hashlib
import json
import re
import uuid

from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_operations


def proposal(doc):
    goal = (doc.get('goal_planning') or {}).get('goal')
    if not goal or not goal_followup.valid(goal) or goal['action'] != 'draft' or goal['id']:
        return None
    if doc.get('goal_receipt') or doc.get('goal_execution_bound') or doc.get('connection_task_id'):
        return None
    if goal['evidence'] not in doc['text'] or len(goal['steps']) != 1:
        return None
    step = goal['steps'][0]
    if step['owner'] != 'ai' or step['depends_on']:
        return None
    operation = step.get('operation')
    if operation is None:
        match = re.fullmatch(r'wait\s+(\d+)\s+seconds[.]?', step['title'], re.I)
        if not match or not re.search(r'\b' + match[1] + r'\s+seconds\b', doc['text'], re.I):
            return None
        operation = dict(name='runtime.wait', arguments={'seconds': match[1]}, acceptance='elapsed')
    if operation['name'] != 'runtime.wait' or not goal_operations.valid(operation):
        return None
    decision = dict(goal, action='create', steps=[dict(step, operation=operation)])
    digest = hashlib.sha256(json.dumps(decision, sort_keys=True).encode()).hexdigest()
    return decision, dict(title=goal['title'], seconds=operation['arguments']['seconds'], digest=digest)


def project(doc):
    result = proposal(doc)
    return result[1] if result else None


def confirm(host, c, actor, account, body):
    if set(body) != {'action','revision','thread','id','digest'} or body['thread'] != account['thread'] or body['revision'] != account['revision']:
        raise host.Rejected('CHANGED', 409)
    row = c.execute("SELECT * FROM turns WHERE actor=? AND thread=? AND id=? AND status='succeeded'",
                    (actor, body['thread'], body['id'])).fetchone()
    if not row or c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',(actor, body['thread'])).fetchone():
        raise host.Rejected('NOT_FOUND', 404)
    doc = host.unseal(actor, row['id'], row['document'])
    result = proposal(doc)
    if not result or result[1]['digest'] != body['digest']:
        raise host.Rejected('CHANGED', 409)
    ident = goal_followup.apply(host,c,actor,row['thread'],row['id'],doc['text'],result[0])
    expected = str(uuid.uuid5(uuid.NAMESPACE_URL,'guduu-goal:'+actor+':'+row['id']))
    if ident != expected:
        raise host.Rejected('CHANGED', 409)
    doc['goal_receipt'] = ident
    doc['saved_wait_confirmed'] = True
    c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(host.seal(actor,row['id'],doc),actor,row['id']))
