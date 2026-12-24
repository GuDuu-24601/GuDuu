# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Actor-scoped tasks, durable read goals and optional one-shot aggregate review."""
import json
import time
import uuid

from guduu_personal.connectors import read_diagnostics as diag
from . import chat_execution as chat, goal_automation as flow, goal_cadence


def install(c):
    c.execute("""CREATE TABLE IF NOT EXISTS resident_tasks(
        actor TEXT, goal TEXT, thread TEXT, state TEXT DEFAULT 'waiting',
        attempt TEXT UNIQUE, evidence TEXT, proof TEXT, updated REAL,
        PRIMARY KEY(actor,goal))""")


def status(c, actor, ident, goal, verified):
    if not goal.get('chat_review'):
        return '。已核驗只讀回執。', 'delivered'
    row = c.execute('SELECT * FROM resident_tasks WHERE actor=? AND goal=?', (actor, ident)).fetchone()
    if row and row['state'] == 'waiting':
        return '。等待模型核驗。', 'active'
    if row and row['state'] == 'sending' and time.time()-row['updated'] < 150:
        return '。模型核驗中。', 'active'
    if row and row['state'] == 'verified' and row['proof'] and row['evidence'] == json.dumps(verified['evidence_ids']):
        return '。模型核驗一致，已按實際用量結算。', 'delivered'
    return '。模型或結算未覈實，已停止，請先對帳，勿重發。', 'blocked'


def reduce_read(work, result):
    if not isinstance(result,dict):
        return dict(status='unavailable', reason='incomplete')
    if result.get('status') != 'ready':
        return dict(status='uncertain' if result.get('status') == 'uncertain' else 'unavailable',
                    reason=result.get('reason','unconfirmed'))
    items = result.get('items')
    if (not isinstance(items, list) or result.get('partial') or result.get('next_cursor')
            or result.get('has_more') or result.get('nextPageToken')
            or (work['data']['operation']['name'] == 'github.repositories' and result.get('partial') is not False)):
        return dict(status='unavailable', reason='incomplete')
    return dict(status='ready', partial=False, count=len(items))


def verified(app, c, actor, row):
    host = flow.TransactionHost(app, c)
    ident = row['goal']
    _, goal, _ = chat.source(host, c, actor, row['thread'], ident)
    grant, approved = flow.grant(host, c, actor, ident)
    if not grant or approved['plan'] != flow.fingerprint(goal) or goal.get('status') != 'completed':
        raise ValueError('changed')
    data = chat.report(host, c, actor, ident, goal, grant['id'], approved)
    if not goal.get('chat_review'):
        return None
    if len(data['evidence_ids']) != 1 or goal['milestones'][0]['operation']['name'] != 'github.repositories':
        raise ValueError('scope')
    key = data['evidence_ids'][0]
    run = c.execute('SELECT document FROM personal_goal_runs WHERE actor=? AND id=?', (actor, key)).fetchone()
    return json.dumps([key]), app.unseal(actor, 'goal-run:'+key, run['document'])['result']['count']


class ReadHost:
    """Check an existing GitHub grant without running the write-on-load account migration."""
    def __init__(self, app, actor):
        self.app, self.actor = app, actor

    def __getattr__(self, name):
        return getattr(self.app, name)

    def database(self, **kwargs):
        return self.app.database(readonly=True, timeout=min(2, diag.current().check()))

    def account(self, c, actor):
        if actor != self.actor:
            raise ValueError('CAPABILITY_CHANGED')
        row = c.execute('SELECT document FROM accounts WHERE actor=?', (actor,)).fetchone()
        if not row:
            raise ValueError('ACCOUNT_DISABLED')
        account = self.app.unseal(actor, 'account', row[0])
        if not account.get('enabled') or account.get('ai_data_withdrawn'):
            raise ValueError('ACCOUNT_DISABLED')
        return account


def dispatch(app, work):
    def read():
        github = work['data']['operation']['name'] == 'github.repositories'
        host = ReadHost(app, work['actor']) if github else app
        result = flow.dispatch(host, work)
        if isinstance(result, dict) and result.get('status') == 'ready':
            diag.stage('validate')
        return reduce_read(work, result)
    return diag.bounded((work['actor'], work['id']), read)


def checkpoint(app, work, result):
    """Persist only the reduced response in the sealed attempt, before finalization."""
    actor, key = work['actor'], work['id']
    with app.database() as c:
        run = c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND id=?',(actor,key)).fetchone()
        if not flow.guard.matches(app,run,work) or run['state'] != 'dispatching':
            return False
        data = dict(work['data'], pending_read=dict(attempt=work['data']['attempt'], result=result))
        c.execute('UPDATE personal_goal_runs SET document=? WHERE actor=? AND id=?',
                  (app.seal(actor,'goal-run:'+key,data),actor,key))
    return True


def stop_if_revoked(app, c, actor, ident, expected=None):
    """Retire only this owner's waiting read and exact grant in the caller's transaction."""
    row = c.execute("SELECT thread FROM resident_tasks WHERE actor=? AND goal=? AND state='waiting'",
                    (actor, ident)).fetchone()
    grant, approved = flow.grant(app, c, actor, ident)
    if not row or not grant or (expected is not None and grant['id'] != expected):
        return True
    _, record = flow.load(app, c, actor, ident)
    goal = (record or {}).get('goal', {})
    if not goal.get('chat_resident') or goal.get('thread') != row['thread']:
        return True
    host = flow.TransactionHost(app, c)
    # Successful completion also disables the grant before the delivery checkpoint.
    revoked = not grant['enabled'] and goal['status'] != 'completed'
    from guduu_personal.chat.multi_executor import enabled, eligible
    if enabled(app, actor) and not eligible(app, actor, app.account(c, actor)):
        revoked = True
    if not revoked:
        try:
            revoked = (not app.account(c, actor).get('enabled')
                       or any(flow.goal_operations.binding(host, actor, step['operation'])
                              != approved['bindings'].get(step['id']) for step in goal['milestones']))
        except ValueError as exc:
            if str(exc) not in ('CONNECTION_REQUIRED', 'ACCOUNT_DISABLED', 'CAPABILITY_CHANGED'):
                raise
            revoked = True
    if not revoked:
        return False
    key = (actor, ident, grant['id'])
    now = time.time()
    c.execute("UPDATE personal_goal_grants SET enabled=0 WHERE actor=? AND goal=? AND id=?", key)
    c.execute("""UPDATE personal_goal_runs SET state='cancelled',updated=?
                 WHERE actor=? AND goal=? AND grant_id=? AND state IN ('retry_queued','waiting_timer')""",
              (now, *key))
    c.execute("""UPDATE resident_tasks SET state='blocked', updated=?
                 WHERE actor=? AND goal=? AND state='waiting'""", (now, actor, ident))
    if goal['status'] != 'completed':
        goal.update(status='paused', followup_enabled=False, updated=now,
                    execution=dict(state='stopped', reason='scope_changed', grant=grant['id']))
        flow.goal_followup.save(app, c, actor, record)
    return True


def finalize(app, c, actor, ident):
    """Resume locally after a crash, checking the live grant and connection again."""
    for run in c.execute("SELECT * FROM personal_goal_runs WHERE actor=? AND goal=? AND state='dispatching'",
                         (actor,ident)).fetchall():
        data = app.unseal(actor,'goal-run:'+run['id'],run['document'])
        saved = data.get('pending_read')
        if not saved:
            continue
        if saved['attempt'] != data['attempt']:
            raise ValueError('stale_attempt')
        host = flow.TransactionHost(app,c)
        work = dict(actor=actor,goal=ident,step=run['step'],id=run['id'],grant_id=run['grant_id'],data=data,poll=False)
        result = saved['result']
        if result['status'] == 'ready':
            try:
                if not flow.permitted(host,work) or flow.goal_operations.binding(
                        host,actor,data['operation']) != data['binding']:
                    raise ValueError('changed')
                flow.check_inputs(host,work)
            except ValueError:
                result = dict(status='unavailable',reason='scope_changed',diagnostic=result['diagnostic'])
        flow.settle(host,work,result,time.time())
        stop_if_revoked(app, c, actor, ident, run['grant_id'])
        return True
    return False


def advance(app, actor, ident):
    """Claim through the shared executor. Never hold a write lock over I/O."""
    if not chat.resident(app, actor):
        raise ValueError('owner')
    args = (actor, ident)
    with app.database() as c:
        row = c.execute("SELECT * FROM resident_tasks WHERE actor=? AND goal=? AND state='waiting'", args).fetchone()
        if not row or goal_cadence.chat_busy(c, actor):
            return
        if finalize(app,c,actor,ident):
            return
        if stop_if_revoked(app, c, actor, ident):
            return
        _, goal, _ = chat.source(flow.TransactionHost(app, c), c, actor, row['thread'], ident)
        grant, approved = flow.grant(app, c, actor, ident)
        if not grant or approved['plan'] != flow.fingerprint(goal):
            return
    work = flow.claim(app, actor, ident, time.time(), resident_read=True)
    if work:
        result = dispatch(app, work)
        if checkpoint(app,work,result):
            with app.database() as c:
                finalize(app,c,actor,ident)
        return
    with app.database() as c:
        if stop_if_revoked(app, c, actor, ident, grant['id']):
            return
        _, record = flow.load(app, c, actor, ident)
        if record['goal']['status'] != 'completed':
            return
        check = verified(app, c, actor, row)
        if check is None:
            c.execute("UPDATE resident_tasks SET state='done' WHERE actor=? AND goal=?", args)
            return
        attempt = uuid.uuid4().hex
        if not c.execute("""UPDATE resident_tasks SET state='sending',attempt=?,updated=?,evidence=?
            WHERE actor=? AND goal=? AND state='waiting'""", (attempt,time.time(),check[0],*args)).rowcount:
            return
    try:
        proof = review(app, actor, row, attempt, check)
        if not proof:
            raise ValueError('proof')
    except Exception:
        with app.database() as c:
            c.execute("UPDATE resident_tasks SET state='blocked' WHERE actor=? AND goal=? AND attempt=?", (*args,attempt))
        raise
    with app.database() as c:
        if verified(app, c, actor, row) != check:
            raise ValueError('stale')
        c.execute("UPDATE resident_tasks SET state='verified',proof=? WHERE actor=? AND goal=? AND attempt=? AND state='sending'", (proof,*args,attempt))


def review(app, actor, row, attempt, check):
    raise ValueError('settlement')  # The official credit ledger is not included.
