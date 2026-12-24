# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable half-hour checks. Continuation reuses existing consent and receipts."""
from guduu_personal.goals import goal_cadence
import time
import uuid
from guduu_personal.goals import goal_automation
from guduu_personal.goals import goal_followup
import goal_worker_health
from guduu_personal.connectors import connection_tasks
from guduu_personal.connectors import connector_task_adapter as adapters

INTERVAL = 1800
ACTIVE = ('planned', 'active', 'blocked')


def install(c):
    c.execute("CREATE TABLE IF NOT EXISTS personal_goal_heartbeats(actor TEXT,goal TEXT,id TEXT,started REAL,finished REAL,state TEXT,reason TEXT,PRIMARY KEY(actor,goal,id))")
    c.execute("CREATE INDEX IF NOT EXISTS goal_heartbeat_due ON personal_goal_heartbeats(actor,goal,started)")


def latest(c, actor, goal):
    return c.execute('SELECT * FROM personal_goal_heartbeats WHERE actor=? AND goal=? ORDER BY started DESC,id DESC LIMIT 1',(actor,goal)).fetchone()


def history(c, actor, goal, before=None):
    # Opaque row IDs plus a time cursor avoid returning another account's history.
    rows=c.execute('SELECT * FROM personal_goal_heartbeats WHERE actor=? AND goal=? AND started<? ORDER BY started DESC,id DESC LIMIT 51',(actor,goal,float('inf') if before is None else before)).fetchall()
    return {'items':[{k:r[k] for k in ('goal','id','started','finished','state','reason')} for r in rows[:50]],'next_before':rows[49]['started'] if len(rows)>50 else None}


def projection(app,c,actor,now=None):
    now=time.time() if now is None else now
    health=goal_worker_health.health(c,now)
    schedule=goal_followup.settings(app,c,actor)  # one settings read per projection
    policy=goal_cadence.policy(app,c,actor,now,schedule)
    if not app.account(c,actor).get('enabled'):
        return {**policy,'state':'disabled','last_check_at':None,'next_check_at':None,'needs_input':[]}
    checks=[];pending=[];due=[]
    for row,value in goal_followup.rows(app,c,actor):
        g=value.get('goal')
        if not g or g.get('status') not in ACTIVE:continue
        r=latest(c,actor,value['id'])
        due.append(goal_cadence.next_check(app,c,actor,r['started'],schedule) if r else now)
        if r:
            checks.append(r)
            current_state,current_reason=classify(app,c,actor,{**g,'_idea':value['id']})
            if r['state']=='needs_input' and current_state=='needs_input':
                pending.append({'goal':value['id'],'thread':g.get('thread',''),'title':g['title'],'reason':current_reason,'connector':bool(g.get('connection_task'))})
    last=c.execute('SELECT max(started) FROM personal_goal_heartbeats WHERE actor=?',(actor,)).fetchone()[0]
    running=any(r['state']=='running' and now-r['started']<300 for r in checks)
    return {**policy,'state':('unavailable' if (health['state']!='running' or 'heartbeat' not in health.get('passes',{})) else 'checking' if running else 'scheduled'),
            'last_check_at':last,'next_check_at':min(due) if due else None,'needs_input':pending}


def classify(app,c,actor,goal):
    if goal.get('status') not in ACTIVE:return 'skipped','goal_inactive'
    from guduu_personal.catalog import launch_policy
    if launch_policy.goal_blocked(goal):return 'blocked','capability_not_released'
    task=goal.get('connection_task')
    if task:
        state=task['state']
        source=c.execute('SELECT status FROM turns WHERE actor=? AND thread=? AND id=?',(actor,task['thread'],task['source_turn'])).fetchone()
        if not source or source['status'] not in ('pending','succeeded'):return 'needs_input','recovery_required'
        if source['status']=='pending':return 'monitoring','operation_running'
        a=app.account(c,actor)
        if not adapters.state(a,task['service'])['readable']:return 'needs_input','authorization_required'
        if task.get('binding') is not None and task['binding']!=adapters.binding(a,task['service']):return 'needs_input','recovery_required'
        if state=='reading' and time.time()-task.get('started',0)>900:return 'needs_input','recovery_required'
        if state=='summarizing' and time.time()-task.get('summary_started',0)>300:return 'needs_input','recovery_required'
        if state=='completed':return 'completed','verified_delivery'
        if state in ('reading','summarizing'):return 'monitoring','operation_running'
        if state=='awaiting_summary':return 'monitoring','analysis_pending'
        return 'needs_input',('authorization_required' if state=='waiting_authorization' else 'recovery_required')
    if not goal.get('milestones'):
        return 'needs_input','planning_required'
    pending,ready=goal_followup.remaining(goal)
    if not pending:return 'needs_input','confirm_outcome'
    if goal.get('execution',{}).get('state')=='waiting_input':return 'needs_input','review_required'
    gr,_=goal_automation.grant(app,c,actor,goal['_idea'])
    if gr and gr['enabled'] and any(s.get('operation') and s.get('owner')=='ai' for s in ready):return 'monitoring','authorized_execution'
    return 'needs_input','manual_step' if any(s.get('owner')=='user' for s in ready) else 'plan_or_approval_required'


def tick(app,now=None):
    fixed_now=now
    now=time.time() if now is None else now;count=0
    with app.database() as c:
        actors=[r[0] for r in c.execute('SELECT DISTINCT actor FROM personal_ideas')]
    for actor in actors:
        with app.database() as c:
            if not app.account(c,actor).get('enabled'):continue
            ids=[v['id'] for _,v in goal_followup.rows(app,c,actor) if (v.get('goal') or {}).get('status') in ACTIVE]
        for ident in ids:
            if fixed_now is None:now=time.time()
            with app.database() as c:
                # Commit the claim before any external call; a crash never replays it.
                _,record=goal_automation.load(app,c,actor,ident)
                if not record or record['goal']['status'] not in ACTIVE:continue
                last=latest(c,actor,ident)
                if last and now<goal_cadence.next_check(app,c,actor,last['started']) and not (last['reason']=='chat_active' and not goal_cadence.chat_busy(c,actor,now)):continue
                c.execute("UPDATE personal_goal_heartbeats SET state='interrupted',reason='previous_check_interrupted',finished=? WHERE actor=? AND goal=? AND state='running'",(now,actor,ident))
                check=uuid.uuid4().hex
                c.execute('INSERT INTO personal_goal_heartbeats VALUES(?,?,?,?,?,?,?)',(actor,ident,check,now,None,'running',''))
            try:
                with app.database() as c:
                    _,record=goal_automation.load(app,c,actor,ident)
                    g=record['goal'] if record else {};task=g.get('connection_task')
                    enabled=app.account(c,actor).get('enabled')
                    source=c.execute('SELECT status FROM turns WHERE actor=? AND thread=? AND id=?',(actor,task['thread'],task['source_turn'])).fetchone() if task else None
                    # A pending/unknown original model turn must not race a second analysis.
                    busy=goal_cadence.chat_busy(c,actor,now)
                    from guduu_personal.catalog import launch_policy
                    released = not launch_policy.goal_blocked(g)
                    resume=released and enabled and not busy and g.get('status') in ACTIVE and task and source and source['status']=='succeeded'
                    readable=resume and adapters.state(app.account(c,actor),task['service'])['readable']
                if readable and task['state'] in ('waiting_authorization','awaiting_summary'):
                    result=connection_tasks.execute(app,actor,ident,task['thread'],task['source_turn'])
                    if result and result['state']=='awaiting_summary':
                        from guduu_personal.billing import task_budget
                        scope=task_budget.background_scope.set(True)
                        try:connection_tasks.summarize(app,actor,ident)
                        finally:task_budget.background_scope.reset(scope)
                elif released and enabled and not busy and not task:
                    goal_automation.tick(app,now,only=(actor,ident))
                with app.database() as c:
                    _,record=goal_automation.load(app,c,actor,ident)
                    if busy:state,reason='monitoring','chat_active'
                    elif not record:state,reason='skipped','goal_deleted'
                    elif record['goal']['status']=='completed':state,reason='completed','verified_completion'
                    else:state,reason=classify(app,c,actor,{**record['goal'],'_idea':ident})
                    c.execute('UPDATE personal_goal_heartbeats SET finished=?,state=?,reason=? WHERE actor=? AND goal=? AND id=?',(time.time(),state,reason,actor,ident,check))
            except Exception:
                with app.database() as c:
                    c.execute("UPDATE personal_goal_heartbeats SET finished=?,state='needs_input',reason='check_failed' WHERE actor=? AND goal=? AND id=?",(time.time(),actor,ident,check))
            count+=1
    return count
