# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Paired-device review for an explicit retry, separate from the original chat run.

Store the pending review on the encrypted source document. Only project the
review while pending. Never reopen a settled turn, its budget or its model calls.
"""
import uuid

from guduu_personal.billing import task_budget
from guduu_personal.connectors import connector_task_adapter as adapters
from guduu_personal.goals import goal_automation
from guduu_personal.privacy import connector_review, privacy_boundary, privacy_pairing, privacy_tasks

KEY = 'connector_retry_review'


def source(app, c, actor, turn, thread):
    row = c.execute('SELECT document FROM turns WHERE actor=? AND thread=? AND id=? '
                    "AND status IN ('succeeded','uncertain') AND NOT EXISTS "
                    '(SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?)',
                    (actor, thread, turn, actor, thread)).fetchone()
    return app.unseal(actor, turn, row['document']) if row else None


def save(app, c, actor, turn, doc):
    c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',
              (app.seal(actor,turn,doc), actor, turn))


def validate(app, c, actor, doc, retry):
    account = app.account(c, actor)
    goal = retry['goal']
    if (not account.get('enabled') or account['thread'] != retry['thread'] or not doc
            or doc.get('connection_task_id') != goal
            or task_budget.account_fingerprint(account) != retry['account']):
        raise app.Rejected('TASK_CONTEXT_CHANGED',409)
    row, record = goal_automation.load(app,c,actor,goal)
    if not row or row['revision'] != retry['goal_revision'] or record['goal']['status'] == 'paused':
        raise app.Rejected('CHANGED',409)
    task = record['goal']['connection_task']
    if (task['source_turn'] != retry['turn'] or task['thread'] != retry['thread']
            or task['service'] != 'gmail' or not adapters.state(account,'gmail')['readable']):
        raise app.Rejected('SOURCE_CHANGED',409)
    return account, record


def start(app, actor, body):
    """Only a still-paired, signed source can resume without a new review."""
    if not privacy_boundary.required() or body['action'] != 'goal_read_resume':
        return False
    with app.database() as c:
        account = app.account(c,actor)
        doc = source(app,c,actor,body['source_turn'],body['thread'])
        if not doc:
            return False
        if doc.get(KEY):
            return True
        row, record = goal_automation.load(app,c,actor,body['goal'])
        task = record['goal']['connection_task'] if record else {}
        if (task.get('service') != 'gmail' or not adapters.state(account,'gmail')['readable']
                or task['state'] not in ('failed','waiting_authorization')):
            return False
        if not privacy_pairing.required() or account['revision'] != body['revision']:
            raise app.Rejected('PRIVACY_DEVICE_REQUIRED',409)
        retry = dict(goal=body['goal'], goal_revision=body['goal_revision'], thread=body['thread'],
                     turn=body['source_turn'], account=task_budget.account_fingerprint(account),
                     nonce=uuid.uuid4().hex)
        validate(app,c,actor,doc,retry)
        device = doc.get('goal_source_device')
        if device:
            try:
                privacy_pairing.check_current(app,c,actor,device)
            except RuntimeError as exc:
                raise app.Rejected('PRIVACY_DEVICE_REVOKED',409) from exc
            retry.update(device=device, signed_source=True)
    advance(app,actor,retry)
    return True


def advance(app,actor,retry):
    from guduu_personal.connectors import connection_tasks
    turn = retry['turn']
    with app.database() as c:
        doc = source(app,c,actor,turn,retry['thread'])
        account, record = validate(app,c,actor,doc,retry)
    privacy_boundary.bind_actor(actor,app.ROOT)
    token = task_budget.begin(app,actor,retry['nonce'])
    try:
        try:
            review = connector_review.preflight(app,actor,retry['nonce'],account,
                adapters.mail_scope(record['text']), retry=retry)
        except privacy_tasks.PrivacyPause as pause:
            with app.database() as c:
                doc = source(app,c,actor,turn,retry['thread'])
                validate(app,c,actor,doc,retry)
                if doc.get(KEY):
                    raise app.Rejected('CHANGED',409)
                doc[KEY] = dict(retry, card=pause.card)
                save(app,c,actor,turn,doc)
            return
        if not retry.get('device'):
            raise app.Rejected('PRIVACY_DEVICE_REQUIRED',409)
        connection_tasks.execute(app,actor,retry['goal'],retry['thread'],turn,
                                 expected_revision=retry['goal_revision'],summarize_fresh=True,
                                 approved_review=review)
        with app.database() as c:
            task_budget.cleanup(c,actor,retry['nonce'])
    finally:
        task_budget.end(token)


def resolve(app,actor,body):
    """Handle only the task's own signed review. Ordinary pauses use chat recovery."""
    turn, thread = body.get('id'), body.get('thread')
    if not isinstance(turn,str) or not isinstance(thread,str):
        return None
    with app.database() as c:
        doc = source(app,c,actor,turn,thread)
        if not doc or not doc.get(KEY):
            return None
        account = app.account(c,actor)
        action = body['action']
        fields = {'action','thread','revision','id'}
        if action == 'privacy_confirm':
            fields.update(('device_proof','review_id','digest'))
        if set(body) != fields or account['revision'] != body['revision'] or account['thread'] != thread:
            raise app.Rejected('CHANGED',409)
        retry = doc.pop(KEY)
        card = retry.pop('card')
        if action == 'privacy_cancel':
            task_budget.cleanup(c,actor,retry['nonce'])
        else:
            validate(app,c,actor,doc,retry)
            from guduu_personal.catalog import launch_policy
            if not (privacy_boundary.required() and privacy_pairing.required()
                    and launch_policy.service_allowed('gmail') and launch_policy.allowed('actions','goal_read_resume')):
                raise app.Rejected('PRIVACY_DEVICE_REQUIRED',409)
            if action == 'privacy_confirm':
                if body['review_id'] != card['id'] or body['digest'] != card['digest']:
                    raise app.Rejected('PRIVACY_REVIEW_CHANGED',409)
                proof = privacy_pairing.verify_review(app,c,actor,body)
                if retry.get('device',proof) != proof:
                    raise app.Rejected('PRIVACY_DEVICE_REVOKED',409)
                retry['device'] = proof
                approval = {k:card[k] for k in ('schema','scope','id','digest')}
                if privacy_boundary.gateway('approve',dict(approval,reviewed=True)).get('approved') is not True:
                    raise app.Rejected('PRIVACY_REVIEW_UNAVAILABLE',409)
            else:
                c.execute('DELETE FROM budget_checkpoints WHERE owner=? AND task=? AND identity=?',
                          (actor,retry['nonce'],card['checkpoint']))
        save(app,c,actor,turn,doc)
    if action != 'privacy_cancel':
        advance(app,actor,retry)
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED',401)
    with app.database() as c:
        return app.jsonify(app.snapshot(c,actor))
