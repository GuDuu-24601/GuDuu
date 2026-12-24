# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Server-bound task budgets, independent of request/checkpoint identities.

Only callers that have validated a same-task relationship may bind a request.
Amounts stay in the original call ledger; grouping never rewrites or refunds it.
"""
import hashlib
import json
from guduu_personal.billing.weekly_usage import UsageError

DEFAULT_CREDITS = 5000
TOP_UP_CREDITS = 5000
UNITS = 1_000_000


def scope(kind, *parts):
    return hashlib.sha256(json.dumps(['task-budget-v2', kind, *parts], separators=(',', ':')).encode()).hexdigest()[:32]


def root(c, owner, task):
    row = c.execute('SELECT root FROM task_budget_links WHERE owner=? AND task=?', (owner, task)).fetchone()
    return row['root'] if row else task


def bind(c, owner, task, parent):
    """Join validated work without multiplying its allowance or dropping spend."""
    target = root(c, owner, parent)
    source = root(c, owner, task)
    if source == target:
        return target
    source_row = c.execute('SELECT * FROM task_budgets WHERE owner=? AND task=?', (owner, source)).fetchone()
    target_row = c.execute('SELECT * FROM task_budgets WHERE owner=? AND task=?', (owner, target)).fetchone()
    if source_row is None and target_row is not None and spend(c, owner, source) == (0, 0):
        # An explicitly validated revision/handoff may reuse a completed legacy
        # request's budget. It retains its spend; it never replays that request.
        if target_row['state']=='complete':
            c.execute("UPDATE task_budgets SET state='open' WHERE owner=? AND task=?", (owner,target))
        c.execute('INSERT OR REPLACE INTO task_budget_links VALUES(?,?,?)', (owner, task, target))
        return target
    rows = c.execute('SELECT * FROM task_budgets WHERE owner=? AND task IN (?,?)', (owner, source, target)).fetchall()
    # A pending quote is an exact approval contract; do not invalidate it by
    # silently merging. An explicit migration/confirmation must resolve it first.
    if any(r['state'] in ('paused', 'cancelled') or r['quote'] for r in rows):
        raise UsageError('TASK_BUDGET_SCOPE_PAUSED')
    # A different request's default/approval cannot increase the target's cap.
    approved = target_row['approved'] if target_row else (source_row['approved'] if source_row else DEFAULT_CREDITS * UNITS)
    members = exposure_roots(c, owner, target) | exposure_roots(c, owner, source)
    if sum(sum(spend(c, owner, member)) for member in members) > approved:
        raise UsageError('TASK_BUDGET_SCOPE_EXCEEDED')
    c.execute("INSERT INTO task_budgets(owner,task,approved,state) VALUES(?,?,?,'open') "
              "ON CONFLICT(owner,task) DO UPDATE SET approved=excluded.approved,state='open'", (owner, target, approved))
    # Flatten all members, including old canonical roots. Historical calls retain
    # their original task IDs and are included by the aggregate spend query.
    c.execute('UPDATE task_budget_links SET root=? WHERE owner=? AND root=?', (target, owner, source))
    c.execute('INSERT OR REPLACE INTO task_budget_links VALUES(?,?,?)', (owner, source, target))
    c.execute('INSERT OR REPLACE INTO task_budget_links VALUES(?,?,?)', (owner, task, target))
    return target


def spend(c, owner, task):
    target = root(c, owner, task)
    row = c.execute("SELECT coalesce(sum(charged),0) AS spent, "
                    "coalesce(sum(CASE WHEN status IN ('reserved','unknown') THEN reserved ELSE 0 END),0) AS held "
                    "FROM paid_calls WHERE owner=? AND (task=? OR task IN "
                    "(SELECT task FROM task_budget_links WHERE owner=? AND root=?))", (owner, target, owner, target)).fetchone()
    return row['spent'], row['held']


def exposure_roots(c, owner, task):
    target = root(c, owner, task)
    members = {target}
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='task_budget_guards'").fetchone():
        for row in c.execute('SELECT task,parent FROM task_budget_guards WHERE owner=?', (owner,)):
            if root(c, owner, row['parent']) == target:
                members.add(root(c, owner, row['task']))
    return members


def exposure(c, owner, task):
    # Provisional routing costs and holds count against the potential target
    # until routing proves this is unrelated or atomically binds the follow-up.
    return sum(sum(spend(c, owner, member)) for member in exposure_roots(c, owner, task))


def guard(c, owner, task, parent):
    source, target = root(c, owner, task), root(c, owner, parent)
    if source != target:
        c.execute('INSERT OR IGNORE INTO task_budget_guards VALUES(?,?,?)', (owner, source, target))


def check_guard(c, owner, task, amount):
    source = root(c, owner, task)
    row = c.execute('SELECT parent FROM task_budget_guards WHERE owner=? AND task=?', (owner, source)).fetchone()
    if not row:
        return
    target = root(c, owner, row['parent'])
    if source == target:
        return
    budget = c.execute('SELECT approved,state,quote FROM task_budgets WHERE owner=? AND task=?', (owner, target)).fetchone()
    if not budget or budget['state'] in ('paused', 'cancelled') or budget['quote'] or exposure(c, owner, target) + amount > budget['approved']:
        raise UsageError('TASK_CONTEXT_BUDGET_REQUIRED')


def release_guard(app, owner, identity):
    if not app.free_allowance.primary_budget(app.ROOT, owner):
        return
    with app.stripe_billing.store(app.ROOT).tx() as ledger:
        ledger.execute('DELETE FROM task_budget_guards WHERE owner=? AND task=?', (owner, root(ledger, owner, identity)))


def prepare_private(app, c, owner, thread, identity, *, parent=None, files=(), routing=False):
    """Use only persisted, same-owner/thread lineage; never model-supplied IDs."""
    if not app.free_allowance.primary_budget(app.ROOT, owner):
        return
    if parent is None:
        sources = {f.get('source_turn') for f in files if f.get('source_turn')}
        if len(sources) == 1:
            parent = next(iter(sources))
    if parent is not None:
        row = c.execute('SELECT id FROM turns WHERE actor=? AND thread=? AND id=?', (owner, thread, parent)).fetchone()
        if not row:
            raise UsageError('TASK_BUDGET_SCOPE_CHANGED')
    store = app.stripe_billing.store(app.ROOT)
    store.bind_task(owner, identity, parent or scope('private', thread, identity))
    if routing and parent is None:
        for row in c.execute('SELECT id,document FROM turns WHERE actor=? AND thread=? AND id!=? ORDER BY created DESC LIMIT 200', (owner, thread, identity)):
            doc = app.unseal(owner, row['id'], row['document'])
            link = doc.get('task_link') or {}
            if link.get('state') == 'linked' and link.get('room') and link.get('event'):
                with store.tx() as ledger:
                    guard(ledger, owner, identity, row['id'])
                break


def bind_followup(app, c, owner, thread, identity, room):
    """Called after the existing destination/intent checks establish a follow-up."""
    if not app.free_allowance.primary_budget(app.ROOT, owner):
        return
    for row in c.execute('SELECT id,document FROM turns WHERE actor=? AND thread=? AND id!=? ORDER BY created DESC LIMIT 200', (owner, thread, identity)):
        doc = app.unseal(owner, row['id'], row['document'])
        link = doc.get('task_link') or {}
        if link.get('room') == room and link.get('state') == 'linked' and link.get('event'):
            store=app.stripe_billing.store(app.ROOT)
            with store.tx() as ledger:
                bind(ledger,owner,scope('channel',room,link['event']),row['id'])
                bind(ledger,owner,identity,row['id'])
            return
    raise UsageError('TASK_BUDGET_SCOPE_CHANGED')
