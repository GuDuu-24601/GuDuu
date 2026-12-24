# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A frozen review allowance within (never in addition to) a task budget.

All charges remain in paid_calls. Unknown reservations count until reconciled.
The normal wallet, task and platform guards still apply to every reservation.
"""
import re
from guduu_personal.billing.weekly_usage import UsageError
from guduu_personal.billing import budget_scopes

UNITS = 1_000_000


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS task_review_limits(owner TEXT, plan TEXT, initial_budget INTEGER NOT NULL, PRIMARY KEY(owner,plan))')
    c.execute('CREATE TABLE IF NOT EXISTS task_review_calls(owner TEXT, task TEXT, plan TEXT NOT NULL, PRIMARY KEY(owner,task))')


def register(store, owner, task, metadata, *, free_budget=None):
    if metadata is None:return
    if (type(metadata) is not dict or set(metadata) != {'plan', 'active'} or
            not isinstance(metadata['plan'], str) or not re.fullmatch('[a-f0-9]{32}', metadata['plan']) or
            type(metadata['active']) is not bool):raise UsageError('INVALID_REVIEW_SCOPE')
    with store.tx() as c:
        install(c)
        root = budget_scopes.root(c, owner, task)
        row = c.execute('SELECT approved FROM task_budgets WHERE owner=? AND task=?', (owner, root)).fetchone()
        initial = free_budget if free_budget is not None else (row['approved'] if row and row['approved'] else budget_scopes.DEFAULT_CREDITS * UNITS)
        c.execute('INSERT OR IGNORE INTO task_review_limits VALUES(?,?,?)', (owner, metadata['plan'], initial))
        if metadata['active']:
            old = c.execute('SELECT plan FROM task_review_calls WHERE owner=? AND task=?', (owner, task)).fetchone()
            if old and old['plan'] != metadata['plan']:raise UsageError('REVIEW_SCOPE_CHANGED')
            c.execute('INSERT OR IGNORE INTO task_review_calls VALUES(?,?,?)', (owner, task, metadata['plan']))


def status(c, owner, plan):
    row = c.execute('SELECT initial_budget FROM task_review_limits WHERE owner=? AND plan=?', (owner, plan)).fetchone()
    if row is None:return None
    usage = c.execute("SELECT coalesce(sum(charged),0) spent, coalesce(sum(CASE WHEN status IN ('reserved','unknown') THEN reserved ELSE 0 END),0) held FROM paid_calls WHERE owner=? AND task IN (SELECT task FROM task_review_calls WHERE owner=? AND plan=?)", (owner, owner, plan)).fetchone()
    limit = row['initial_budget'] * 15 // 100
    return dict(initial_budget=row['initial_budget']/UNITS, limit=limit/UNITS,
                spent=usage['spent']/UNITS, held=usage['held']/UNITS,
                remaining=max(0,limit-usage['spent']-usage['held'])/UNITS)


def remaining(c, owner, task):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='task_review_calls'").fetchone():return None
    row = c.execute('SELECT plan FROM task_review_calls WHERE owner=? AND task=?', (owner,task)).fetchone()
    if row is None:return None
    limit=c.execute('SELECT initial_budget FROM task_review_limits WHERE owner=? AND plan=?',(owner,row['plan'])).fetchone()[0]*15//100
    used=c.execute("SELECT coalesce(sum(charged + CASE WHEN status IN ('reserved','unknown') THEN reserved ELSE 0 END),0) FROM paid_calls WHERE owner=? AND task IN (SELECT task FROM task_review_calls WHERE owner=? AND plan=?)",(owner,owner,row['plan'])).fetchone()[0]
    return max(0,limit-used)


def check(c, owner, task, amount):
    available = remaining(c, owner, task)
    if available is not None and amount > available:raise UsageError('TASK_REVIEW_LIMIT_REACHED')
