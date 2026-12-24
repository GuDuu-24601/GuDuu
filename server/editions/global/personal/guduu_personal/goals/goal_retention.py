# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded retention for derived goal follow-up rows (owner decision, 2026-12-07).

Policy
------
* Billing and evidence data is never pruned here: ledgers, charges, holds,
  settlements, Apple/Stripe receipts and reviews, model usage records, connector
  write journals, scheduled sends and their idempotency keys, goal grants (the
  authorization record behind retained run receipts), goal execution bindings,
  saved analysis reports, and cloud run results.
* "State" of a goal is never touched while the goal is unfinished and unpaused,
  or while it has an open execution outcome. State means the goal document, its
  current follow-up card, the latest daily review and latest heartbeat row, and
  every open run, report, reasoning claim or execution binding. Aged history
  rows behind the latest one are not state and follow the windows below.
* REVIEW_DAYS (90): daily review history, review inbox cards of goals that are
  no longer unfinished, finished heartbeat history, and accepted or discarded
  plan-reasoning proposals.
* NOTICE_DAYS (90): reminder outbox rows that were sent, cancelled or
  superseded. Queued rows and rows whose delivery is still unknown are kept.
* RUN_DETAIL_DAYS (180): provider read payloads of finished runs of completed
  or deleted goals are replaced by a digest summary. The run row, its state,
  operation, binding, input receipts and result status stay as history.
* ORPHAN_DAYS (30): follow-up rows whose goal no longer exists.

Each pass runs in its own short writer transaction and touches at most BATCH
rows (RUN_BATCH for re-sealed runs), so the worker never holds a long write
lock. Every pass is idempotent and re-checks state inside its transaction, so
concurrent workers or API writes cannot cause a wrong deletion.
"""
import hashlib
import json
import time

from guduu_personal.goals import goal_operations
from guduu_personal.goals import idea_board

DAY = 86400
REVIEW_DAYS = 90
NOTICE_DAYS = 90
RUN_DETAIL_DAYS = 180
ORPHAN_DAYS = 30
BATCH = 500
RUN_BATCH = 100

NOTICE_FINAL = ('sent', 'cancelled', 'superseded')
REASONING_FINAL = ('accepted', 'discarded')
RUN_FINAL = ('succeeded', 'failed', 'cancelled')
OPEN_RUNS = ('dispatching', 'pending', 'polling', 'retry_queued', 'suspended', 'uncertain',
             'awaiting_review', 'waiting_timer')
OPEN_EXECUTION = ('waiting_result', 'paused', 'awaiting_review', 'needs_input')
# Only provider read payloads are thinned. Cloud command results are evidence of
# an executed, entitlement-backed command and are kept whole.
THINNABLE = frozenset(name for name, spec in goal_operations.CATALOG.items()
                      if spec['predicate'] in ('read_ready', 'elapsed'))


def install_state(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_retention_cursor(name TEXT PRIMARY KEY,actor TEXT NOT NULL,id TEXT NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_run_retention(actor TEXT NOT NULL,id TEXT NOT NULL,outcome TEXT NOT NULL,at REAL NOT NULL,PRIMARY KEY(actor,id))')


def install(c):
    """Startup migration: retention bookkeeping plus age indexes for bounded scans."""
    install_state(c)
    for table, column in (('personal_goal_reviews', 'created'), ('personal_goal_heartbeats', 'started'),
                          ('personal_goal_outbox', 'created'), ('personal_goal_reasoning', 'day'),
                          ('personal_goal_followups', 'created')):
        if idea_board.table_exists(c, table):
            c.execute(f'CREATE INDEX IF NOT EXISTS {table}_retention ON {table}({column})')


def _goal_missing(alias):
    return f'NOT EXISTS (SELECT 1 FROM personal_ideas i WHERE i.actor={alias}.actor AND i.id={alias}.goal)'


def prune_reviews(c, now):
    if not idea_board.table_exists(c, 'personal_goal_reviews'):return 0
    return c.execute(f'''DELETE FROM personal_goal_reviews WHERE rowid IN (SELECT r.rowid FROM personal_goal_reviews r
        WHERE (r.created<? AND EXISTS (SELECT 1 FROM personal_goal_reviews n WHERE n.actor=r.actor AND n.goal=r.goal
               AND (n.created>r.created OR (n.created=r.created AND n.day>r.day))))
           OR (r.created<? AND {_goal_missing('r')}) LIMIT ?)''',
        (now-REVIEW_DAYS*DAY, now-ORPHAN_DAYS*DAY, BATCH)).rowcount


def prune_heartbeats(c, now):
    if not idea_board.table_exists(c, 'personal_goal_heartbeats'):return 0
    return c.execute(f'''DELETE FROM personal_goal_heartbeats WHERE rowid IN (SELECT h.rowid FROM personal_goal_heartbeats h
        WHERE (h.started<? AND h.state!='running' AND EXISTS (SELECT 1 FROM personal_goal_heartbeats n
               WHERE n.actor=h.actor AND n.goal=h.goal AND (n.started>h.started OR (n.started=h.started AND n.id>h.id))))
           OR (h.started<? AND {_goal_missing('h')}) LIMIT ?)''',
        (now-REVIEW_DAYS*DAY, now-ORPHAN_DAYS*DAY, BATCH)).rowcount


def prune_notices(c, now):
    if not idea_board.table_exists(c, 'personal_goal_outbox'):return 0
    marks = ','.join('?'*len(NOTICE_FINAL))
    return c.execute(f'''DELETE FROM personal_goal_outbox WHERE rowid IN (SELECT rowid FROM personal_goal_outbox
        WHERE state IN ({marks}) AND created<? LIMIT ?)''', (*NOTICE_FINAL, now-NOTICE_DAYS*DAY, BATCH)).rowcount


def prune_reasoning(c, now):
    # A claimed row may mark an in-flight or unconfirmed model call; it is kept.
    if not idea_board.table_exists(c, 'personal_goal_reasoning'):return 0
    today = int(now)//DAY
    return c.execute(f'''DELETE FROM personal_goal_reasoning WHERE rowid IN (SELECT r.rowid FROM personal_goal_reasoning r
        WHERE (r.state IN (?,?) AND r.day<?) OR (r.state!='claimed' AND r.day<? AND {_goal_missing('r')}) LIMIT ?)''',
        (*REASONING_FINAL, today-REVIEW_DAYS, today-ORPHAN_DAYS, BATCH)).rowcount


def _scan(c, name, query, params, limit):
    """Keyset scan over (actor,id) so rows kept by a Python check never starve later rows."""
    cursor = c.execute('SELECT actor,id FROM personal_goal_retention_cursor WHERE name=?', (name,)).fetchone()
    actor, ident = (cursor['actor'], cursor['id']) if cursor else ('', '')
    rows = c.execute(query+' AND (actor>? OR (actor=? AND id>?)) ORDER BY actor,id LIMIT ?',
                     (*params, actor, actor, ident, limit)).fetchall()
    if len(rows) < limit:
        c.execute('DELETE FROM personal_goal_retention_cursor WHERE name=?', (name,))
    else:
        c.execute('INSERT INTO personal_goal_retention_cursor VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET actor=excluded.actor,id=excluded.id',
                  (name, rows[-1]['actor'], rows[-1]['id']))
    return rows


def _open_execution(c, actor, goal):
    checks = (('personal_goal_runs', 'state IN (%s)' % ','.join('?'*len(OPEN_RUNS)), OPEN_RUNS),
              ('personal_goal_execution', 'state IN (%s)' % ','.join('?'*len(OPEN_EXECUTION)), OPEN_EXECUTION),
              ('personal_goal_reports', "state IN ('queued','running')", ()),
              ('personal_goal_reasoning', "state='claimed'", ()))
    return any(idea_board.table_exists(c, table) and
               c.execute(f'SELECT 1 FROM {table} WHERE actor=? AND goal=? AND {clause} LIMIT 1', (actor, goal, *args)).fetchone()
               for table, clause, args in checks)


def _goal(app, c, actor, ident, cache):
    """None for a deleted goal, else the goal document (possibly empty)."""
    key = (actor, ident)
    if key not in cache:
        row = c.execute('SELECT document FROM personal_ideas WHERE actor=? AND id=?', (actor, ident)).fetchone()
        cache[key] = (app.unseal(actor, idea_board.KIND+ident, row['document']).get('goal') or {}) if row else None
    return cache[key]


def unfinished(goal):
    return goal.get('status') in ('planned', 'active', 'blocked') and goal.get('followup_enabled', True) is not False


def prune_cards(app, c, now):
    """Review inbox cards: orphans after ORPHAN_DAYS, other non-unfinished goals after REVIEW_DAYS."""
    if not idea_board.table_exists(c, 'personal_goal_followups'):return 0
    removed = 0;cache = {}
    rows = _scan(c, 'followup_cards', 'SELECT actor,id,goal,created FROM personal_goal_followups WHERE created<?',
                 (now-ORPHAN_DAYS*DAY,), BATCH)
    for row in rows:
        goal = _goal(app, c, row['actor'], row['goal'], cache)
        if goal is None:pass
        elif row['created'] >= now-REVIEW_DAYS*DAY or unfinished(goal) or _open_execution(c, row['actor'], row['goal']):continue
        removed += c.execute('DELETE FROM personal_goal_followups WHERE actor=? AND id=? AND created=?',
                             (row['actor'], row['id'], row['created'])).rowcount
    return removed


def digest(value):
    # Same digest as the step execution evidence written by goal_automation.settle.
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def summary(result):
    if type(result) is not dict:return {'status': 'unavailable', 'retention': 'detail_pruned', 'digest': digest(result)}
    kept = {k: result[k] for k in ('status', 'reason', 'partial', 'wake_at') if k in result and type(result[k]) in (str, bool, int, float)}
    return {**kept, 'retention': 'detail_pruned', 'digest': digest(result)}


def thin(data):
    value = dict(data)
    if 'result' in value:value['result'] = summary(value['result'])
    if type(value.get('retry_history')) is list:
        value['retry_history'] = [thin(item) if type(item) is dict else item for item in value['retry_history']]
    return value


def thin_runs(app, c, now):
    """Replace read payloads of finished runs of completed or deleted goals with a summary."""
    if not idea_board.table_exists(c, 'personal_goal_runs'):return 0
    marks = ','.join('?'*len(RUN_FINAL))
    rows = _scan(c, 'run_details', f'''SELECT actor,id,goal,state,updated,document FROM personal_goal_runs r
        WHERE state IN ({marks}) AND updated<? AND NOT EXISTS
        (SELECT 1 FROM personal_goal_run_retention k WHERE k.actor=r.actor AND k.id=r.id)''',
                 (*RUN_FINAL, now-RUN_DETAIL_DAYS*DAY), RUN_BATCH)
    thinned = 0;cache = {}
    for row in rows:
        goal = _goal(app, c, row['actor'], row['goal'], cache)
        if goal is not None and goal.get('status') != 'completed':continue
        if _open_execution(c, row['actor'], row['goal']):continue
        data = app.unseal(row['actor'], 'goal-run:'+row['id'], row['document'])
        if (data.get('operation') or {}).get('name') not in THINNABLE:
            c.execute('INSERT OR IGNORE INTO personal_goal_run_retention VALUES(?,?,?,?)', (row['actor'], row['id'], 'evidence_kept', now))
            continue
        changed = c.execute('UPDATE personal_goal_runs SET document=? WHERE actor=? AND id=? AND state=? AND updated=?',
                            (app.seal(row['actor'], 'goal-run:'+row['id'], thin(data)), row['actor'], row['id'], row['state'], row['updated'])).rowcount
        if changed:
            c.execute('INSERT OR IGNORE INTO personal_goal_run_retention VALUES(?,?,?,?)', (row['actor'], row['id'], 'detail_pruned', now))
            thinned += 1
    return thinned


def purge(app, now=None):
    """One bounded retention cycle; each table uses its own short transaction."""
    now = time.time() if now is None else now;count = 0
    with app.database(readonly=True) as c:
        if not idea_board.table_exists(c, 'personal_ideas'):return 0
    for operation in (prune_reviews, prune_heartbeats, prune_notices, prune_reasoning):
        with app.database() as c:count += operation(c, now)
    for operation in (prune_cards, thin_runs):
        with app.database() as c:
            install_state(c)
            count += operation(app, c, now)
    return count
