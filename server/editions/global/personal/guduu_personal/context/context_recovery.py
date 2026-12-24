# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit recovery of a planned, text-only turn rejected before reply dispatch."""
import hashlib
import sqlite3
from guduu_personal.billing import task_budget

CODES = frozenset(('CONTEXT_MESSAGE_LIMIT', 'CONTEXT_TOTAL_LIMIT',
                   'CONTEXT_MESSAGE_COUNT', 'CONTEXT_BYTE_LIMIT'))


def eligible(document, events, account, *, released_reply=False):
    failure = document.get('failure_diagnostic') or {}
    plan = document.get('goal_planning') or {}
    goal = plan.get('goal') or {}
    retry_released = (released_reply and (document.get('context_recovery') or {}).get('version') == 1
                      and document.get('failure_notice') == 'unconfirmed')
    if ((not retry_released and (failure.get('stage') != 'context_admission' or failure.get('code') not in CODES))
            or goal.get('action') != 'draft' or goal.get('id') or not goal.get('steps')
            or not document.get('conversation_judgment')):
        return False
    if any(document.get(k) for k in (
            'attachments', 'file_retry', 'connection_task_id', 'goal_receipt',
            'goal_execution_bound', 'authorized_read_results', 'skill_id')):
        return False
    if not events or events[-1].get('event') != 'request_finished':
        return False
    expected = hashlib.sha256(task_budget.account_fingerprint(account).encode()).hexdigest()
    snapshots = [e for e in events if e.get('event') == 'authorization_snapshot']
    if not snapshots or snapshots[-1].get('reference_sha256') != expected:
        return False
    # Each provider dispatch must have a terminal returned receipt. Pauses before
    # dispatch may leave model_started entries, which grant no execution evidence.
    active = 0
    rejection = None
    failed_before_dispatch = False
    for event in events:
        kind = event.get('event')
        if not isinstance(kind, str) or kind.startswith('tool_') or kind == 'checkpoint_uncertain':
            return False
        if kind == 'model_failed':
            if not retry_released or active: return False
            failed_before_dispatch = True
        if kind == 'model_dispatched':
            active += 1
            rejection = None
            failed_before_dispatch = False
        elif kind == 'model_finished':
            if active != 1 or event.get('status') != 'returned':
                return False
            active -= 1
        elif kind == 'context_rejected':
            rejection = event
    return bool(active == 0 and rejection and rejection.get('status') == 'not_dispatched'
                and rejection.get('reason') in CODES
                and (rejection.get('replay_shape') or {}).get('stage') == 'assembly'
                and (failed_before_dispatch if retry_released else rejection.get('reason') == failure.get('code')))



def released_reply(host, actor, identity, document):
    """Released means trusted transport settled with not_dispatched=True.

    Require both journals to be readable, every task call terminal, and every
    reply call released with zero charge. Missing or unknown evidence fails closed.
    """
    if (document.get('context_recovery') or {}).get('version') != 1:
        return False
    found = False
    try:
        for name in ('subscriptions.sqlite3', 'apple-sandbox-usage.sqlite3'):
            with sqlite3.connect((host.ROOT/name).resolve().as_uri()+'?mode=ro', uri=True) as ledger:
                for purpose, status, charged in ledger.execute(
                        'SELECT purpose,status,charged FROM paid_calls WHERE owner=? AND task=?',
                        (actor, identity)):
                    if status not in ('settled', 'released'):return False
                    if purpose == 'dialogue':
                        if status != 'released' or charged != 0:return False
                        found = True
    except (sqlite3.Error, OSError, AttributeError):
        return False
    return found


def resume(host, c, actor, account, body):
    required = {'action', 'revision', 'thread', 'id', 'consent', 'client_surface'}
    if set(body) != required or body.get('consent') is not True:
        raise host.Rejected('INVALID_REQUEST')
    if body['revision'] != account['revision'] or body['thread'] != account['thread']:
        raise host.Rejected('CHANGED', 409)
    row = c.execute('SELECT * FROM turns WHERE actor=? AND thread=? AND id=?',
                    (actor, body['thread'], body['id'])).fetchone()
    if not row:
        raise host.Rejected('NOT_FOUND', 404)
    doc = host.unseal(actor, row['id'], row['document'])
    if row['status'] != 'uncertain':
        return None
    if c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',
                 (actor, row['thread'])).fetchone():
        raise host.Rejected('NOT_FOUND', 404)
    if c.execute("SELECT 1 FROM turns WHERE actor=? AND id!=? AND status='pending'",
                 (actor, row['id'])).fetchone():
        raise host.Rejected('NOT_READY', 409)
    rows = c.execute('SELECT * FROM personal_execution_trace WHERE actor=? AND turn=? ORDER BY created,id',
                     (actor, row['id'])).fetchall()
    events = [host.unseal(actor, 'trace:'+row['id']+':'+r['id'], r['document']) for r in rows]
    if not eligible(doc, events, account, released_reply=released_reply(host, actor, row['id'], doc)):
        raise host.Rejected('CONTEXT_RECOVERY_UNSAFE', 409)
    doc['budget_request'] = dict(action='send', revision=account['revision'],
                                thread=row['thread'], id=row['id'], text=doc['text'],
                                consent=True, client_surface=body['client_surface'])
    doc['context_recovery'] = {'version': 1, 'source_created': (doc.get('context_recovery') or {}).get('source_created', row['created'])}
    doc.pop('failure_diagnostic', None)
    doc.pop('failure_notice', None)
    return doc


def available(host, c, actor, account, row, document):
    if row['status'] != 'uncertain' or not (document.get('failure_diagnostic') or document.get('context_recovery')):
        return False
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='personal_execution_trace'").fetchone():
        return False
    rows = c.execute('SELECT * FROM personal_execution_trace WHERE actor=? AND turn=? ORDER BY created,id',
                     (actor, row['id'])).fetchall()
    events = [host.unseal(actor, 'trace:'+row['id']+':'+r['id'], r['document']) for r in rows]
    return eligible(document, events, account, released_reply=released_reply(host, actor, row['id'], document))
