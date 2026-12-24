# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Actor-owned ideas; explicitly requested, metered goal planning."""
import math
import time
import uuid

KIND = 'idea-board:v1:'
MAX_IDEAS = 500
PLANNING_TIMEOUT = 900


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_ideas (actor TEXT NOT NULL,id TEXT NOT NULL,revision TEXT NOT NULL,document TEXT NOT NULL,PRIMARY KEY(actor,id))')


def finished_connection_check(value):
    goal=(value or {}).get('goal') or {}
    return bool(goal.get('connection_task')) and goal.get('status')=='completed'


def at_limit(app, c, actor):
    """Completed connector checks are system records and never block new goals or ideas."""
    count=c.execute('SELECT count(*) FROM personal_ideas WHERE actor=?',(actor,)).fetchone()[0]
    if count<MAX_IDEAS:return False
    if count>=2*MAX_IDEAS:return True
    finished=sum(1 for r in c.execute('SELECT id,document FROM personal_ideas WHERE actor=?',(actor,)).fetchall()
                 if finished_connection_check(app.unseal(actor,KIND+r['id'],r['document'])))
    return count-finished>=MAX_IDEAS


# Run states whose external outcome is still open. Deleting their goal would
# lose the reconciliation surface, so the user resolves them first.
OPEN_RUN_STATES=('dispatching','pending','polling','retry_queued','suspended')


def table_exists(c, name):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def goal_busy(app, c, actor, ident, goal):
    now=time.time()
    planning=goal.get('planning',{})
    if planning.get('state')=='running' and not planning_expired(goal):return True
    task=goal.get('connection_task') or {}
    if task.get('state')=='reading' and now-task.get('started',now)<=900:return True
    if task.get('state')=='summarizing' and now-task.get('summary_started',now)<=300:return True
    if table_exists(c,'personal_goal_runs'):
        for run in c.execute('SELECT id,state,document FROM personal_goal_runs WHERE actor=? AND goal=?',(actor,ident)):
            if run['state'] in OPEN_RUN_STATES:return True
            if run['state']=='uncertain' and app.unseal(actor,'goal-run:'+run['id'],run['document'])['operation']['name'].startswith('cloud.'):return True
    if table_exists(c,'personal_goal_reports') and c.execute(
            "SELECT 1 FROM personal_goal_reports WHERE actor=? AND goal=? AND state='running' AND updated>?",(actor,ident,now-300)).fetchone():
        return True
    return False


def delete_goal_rows(c, actor, ident):
    """Remove per-goal follow-up state. Run receipts stay as an audit of external actions."""
    for table in ('personal_goal_grants','personal_goal_followups','personal_goal_reviews',
                  'personal_goal_heartbeats','personal_goal_reasoning'):
        if table_exists(c,table):c.execute(f'DELETE FROM {table} WHERE actor=? AND goal=?',(actor,ident))
    if table_exists(c,'personal_goal_runs'):
        c.execute("UPDATE personal_goal_runs SET state='cancelled' WHERE actor=? AND goal=? AND state='waiting_timer'",(actor,ident))
    if table_exists(c,'personal_goal_reports'):
        c.execute("UPDATE personal_goal_reports SET state='cancelled' WHERE actor=? AND goal=? AND state='queued'",(actor,ident))


def valid_id(value):
    try: return type(value) is str and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError): return False


def text(app, value, limit):
    if type(value) is not str or not value.strip() or len(value) > limit or '\x00' in value:
        raise app.Rejected('INVALID_REQUEST')
    return value.strip()


def planning_expired(goal):
    planning=goal.get('planning',{})
    return planning.get('state')=='running' and time.time()-planning.get('started',time.time())>PLANNING_TIMEOUT


def projection(value):
    # Provider results are exposed only through connection_tasks.project, which
    # revalidates the current grant; the goal index contains progress only.
    goal=value.get('goal')
    from guduu_personal.catalog import launch_policy
    blocked = bool(goal and launch_policy.goal_blocked(goal))
    if goal and planning_expired(goal):
        goal={**goal,'planning':{**goal['planning'],'state':'needs_input','reason':'planning_unconfirmed'}}
        value={**value,'goal':goal}
    if goal and 'connection_task' in goal:
        task=goal['connection_task']
        events=[{k:e[k] for k in ('id','at','operation','state','count') if k in e} for e in task.get('events',[])]
        value={**value,'goal':{**{k:v for k,v in goal.items() if k!='connection_task'},'execution_events':events}}
    elif goal:
        events=[]
        for step in goal.get('milestones',[]):
            for e in step.get('execution_evidence',[]):
                events.append({'id':str(e.get('run',''))+':'+str(e.get('at','')),
                               'at':e.get('at',0),'operation':'step','title':step.get('title',''),
                               'state':e.get('state','unconfirmed')})
        value={**value,'goal':{**goal,'execution_events':sorted(events,key=lambda e:e['at'])}}
    if blocked:
        value={**value,'goal':{**value['goal'],'execution':launch_policy.goal_status(),
                              'blocker':'CAPABILITY_NOT_RELEASED','next_step':''}}
    return value


def handle(app, actor, body):
    mode = body.get('mode')
    base = {'action', 'mode', 'revision'}
    extra = {'list':set(), 'create':{'id','text','created'}, 'stage':{'id','stage'}, 'edit':{'id','text'}, 'delete':{'id'}, 'convert':{'id','title'}, 'convert_plan':{'id','title'}, 'plan':{'id'}, 'milestone':{'id','milestone_id','title','completed'},'goal_state':{'id','status'},'delete_goal':{'id'}}
    if body.get('action') != 'personal_ideas' or type(mode) is not str or mode not in extra or set(body) != base | extra[mode] or type(body.get('revision')) is not str:
        raise app.Rejected('INVALID_REQUEST')
    if mode != 'list' and not valid_id(body['id']): raise app.Rejected('INVALID_REQUEST')
    work = None
    restricted = mode == 'list' and getattr(app, 'resident_chat_actor', None) == actor
    with (app.database(readonly=True) if restricted else app.database()) as c:
        if mode == 'list':
            values = [projection(app.unseal(actor,KIND+r['id'],r['document'])) | {'revision':r['revision']} for r in c.execute('SELECT * FROM personal_ideas WHERE actor=?',(actor,))]
            if app.identify() != actor: raise app.Rejected('LOGIN_REQUIRED',401)
            return {'idea_board': {'items':sorted(values,key=lambda v:(v['created'],v['id']),reverse=True), 'limit':MAX_IDEAS, 'operations':['edit','delete','delete_goal'], 'native_actions':['app.idea_edit','app.idea_delete']}}
        ident = body['id']
        row = c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
        saved = app.unseal(actor,KIND+ident,row['document']) if row else None
        changed = False
        if mode == 'create':
            value = text(app,body['text'],4000); created = body['created']
            if type(created) not in (int,float) or not math.isfinite(created) or not 0 <= created <= time.time()+86400:
                raise app.Rejected('INVALID_REQUEST')
            if saved:
                if saved['text'] != value: raise app.Rejected('CHANGED',409)
            else:
                if body['revision']: raise app.Rejected('CHANGED',409)
                if at_limit(app,c,actor):
                    raise app.Rejected('IDEAS_LIMIT',409)
                saved = {'id':ident,'text':value,'created':created,'stage':'inbox','goal':None}; changed = True
        else:
            if not saved: raise app.Rejected('IDEA_NOT_FOUND',404)
            if mode == 'delete_goal':
                # Explicit, revision-bound deletion of a converted idea and its goal.
                if not saved.get('goal'): raise app.Rejected('GOAL_NOT_FOUND',404)
                if body['revision'] != row['revision']: raise app.Rejected('CHANGED',409)
                if app.identify() != actor: raise app.Rejected('LOGIN_REQUIRED',401)
                if goal_busy(app,c,actor,ident,saved['goal']): raise app.Rejected('GOAL_EXECUTION_UNCONFIRMED',409)
                c.execute('DELETE FROM personal_ideas WHERE actor=? AND id=? AND revision=?',(actor,ident,row['revision']))
                delete_goal_rows(c,actor,ident)
                return {'deleted_idea':ident,'deleted_goal':saved['goal'].get('id','')}
            if mode in ('edit','delete'):
                # The idea row also owns its goal; this interface must not erase it.
                if saved.get('goal') is not None: raise app.Rejected('IDEA_ALREADY_CONVERTED',409)
                if body['revision'] != row['revision']: raise app.Rejected('CHANGED',409)
                if mode == 'delete':
                    if app.identify() != actor: raise app.Rejected('LOGIN_REQUIRED',401)
                    c.execute('DELETE FROM personal_ideas WHERE actor=? AND id=? AND revision=?',(actor,ident,row['revision']))
                    return {'deleted_idea':ident}
                value = text(app,body['text'],4000)
                if saved['text'] != value:
                    saved['text'] = value; changed = True
            elif mode == 'stage':
                if body['stage'] not in ('inbox','aside'): raise app.Rejected('INVALID_REQUEST')
                if saved['goal'] is not None: raise app.Rejected('IDEA_ALREADY_CONVERTED',409)
                if saved['stage'] != body['stage']:
                    if body['revision'] != row['revision']: raise app.Rejected('CHANGED',409)
                    saved['stage'] = body['stage']; changed = True
            elif mode == 'goal_state':
                if not saved['goal']: raise app.Rejected('GOAL_NOT_FOUND',404)
                if body['status'] not in ('active','completed','paused'):raise app.Rejected('INVALID_REQUEST')
                if body['status']=='completed' and (not saved['goal'].get('milestones') or any(not step['completed'] for step in saved['goal'].get('milestones',[]))):raise app.Rejected('GOAL_STEPS_INCOMPLETE',409)
                if body['status']=='completed':
                    from guduu_personal.goals import goal_investigation
                    if not goal_investigation.completion_ready(app,c,actor,body['id']):raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
                if saved['goal']['status']!=body['status']:
                    if body['revision']!=row['revision']:raise app.Rejected('CHANGED',409)
                    if not saved['goal'].get('thread') and hasattr(app,'account'):saved['goal']['thread']=app.account(c,actor)['thread']
                    saved['goal'].update(status=body['status'],followup_enabled=body['status']=='active',next_check_at=time.time()+86400)
                    if body['status']=='completed':saved['goal']['completion_evidence']={'source':'user_toggle'}
                    changed=True
            elif mode == 'plan':
                if not saved['goal']: raise app.Rejected('GOAL_NOT_FOUND',404)
                if saved['goal'].get('milestones') or saved['goal']['status'] not in ('planned','active'):
                    raise app.Rejected('CHANGED',409)
                # A duplicate or interrupted request is reconciled, never replayed.
                if body['revision'] == row['revision'] and (saved['goal'].get('planning',{}).get('state') != 'running' or planning_expired(saved['goal'])):
                    changed = True
            elif mode == 'milestone':
                if not saved['goal']: raise app.Rejected('GOAL_NOT_FOUND',404)
                title = text(app,body['title'],160)
                if not valid_id(body['milestone_id']) or type(body['completed']) is not bool: raise app.Rejected('INVALID_REQUEST')
                milestones = saved['goal'].get('milestones',[])
                existing = next((m for m in milestones if m['id']==body['milestone_id']),None)
                desired = {**(existing or {}),'id':body['milestone_id'],'title':title,'completed':body['completed']}
                if existing != desired:
                    if body['revision'] != row['revision']: raise app.Rejected('CHANGED',409)
                    if existing is None and len(milestones)>=50: raise app.Rejected('MILESTONES_LIMIT',409)
                    if existing is None and body['completed']: raise app.Rejected('INVALID_REQUEST')
                    done={m['id'] for m in milestones if m['completed']}
                    if body['completed'] and not set(desired.get('depends_on',[]))<=done:raise app.Rejected('GOAL_DEPENDENCY_INCOMPLETE',409)
                    if not body['completed'] and any(m['completed'] and desired['id'] in m.get('depends_on',[]) for m in milestones):raise app.Rejected('GOAL_DEPENDENCY_INCOMPLETE',409)
                    desired['completion_evidence']={'source':'user_toggle','at':time.time()}
                    if not body['completed'] and saved['goal']['status']=='completed':saved['goal'].update(status='active',followup_enabled=True)
                    saved['goal']['milestones'] = [desired if m['id']==desired['id'] else m for m in milestones] if existing else milestones+[desired]
                    changed = True
            else:
                title = text(app,body['title'],160)
                if saved['goal'] is not None:
                    if saved['goal']['title'] != title: raise app.Rejected('CHANGED',409)
                else:
                    if body['revision'] != row['revision']: raise app.Rejected('CHANGED',409)
                    saved['goal'] = {'id':str(uuid.uuid4()),'title':title,'created':time.time(),'status':'planned'}
                    saved['stage'] = 'converted'; changed = True
        if changed and mode in ('convert_plan','plan'):
            account = app.account(c,actor)
            if not account.get('enabled'): raise app.Rejected('AI_DISABLED',409)
            claim = str(uuid.uuid4())
            saved['goal']['planning'] = {'state':'running','request':claim,'started':time.time()}
            saved['goal'].setdefault('thread',account.get('thread',''))
            work = (claim,account)
        if changed and mode=='milestone' and saved.get('goal'):
            saved['goal'].update(updated=time.time(),next_check_at=time.time()+86400)
            done={s['id'] for s in saved['goal'].get('milestones',[]) if s['completed']}
            ready=[s for s in saved['goal'].get('milestones',[]) if not s['completed'] and set(s.get('depends_on',[]))<=done]
            saved['goal']['next_step']=ready[0]['title'] if ready else ''
        revision = str(uuid.uuid4()) if changed else row['revision']
        if changed:
            c.execute('INSERT INTO personal_ideas VALUES (?,?,?,?) ON CONFLICT(actor,id) DO UPDATE SET revision=excluded.revision,document=excluded.document',
                      (actor,ident,revision,app.seal(actor,KIND+ident,saved)))
        if app.identify() != actor: raise app.Rejected('LOGIN_REQUIRED',401)
        result = {'idea':projection(saved) | {'revision':revision}}
    if work:
        return plan_goal(app,actor,ident,revision,*work)
    return result


def plan_goal(app,actor,ident,revision,claim,account):
    """The claim commits before model admission; late plans cannot overwrite edits."""
    from guduu_personal.goals import goal_followup
    from guduu_personal.goals import goal_planning
    from guduu_personal.billing import task_budget
    prompt = 'Plan the selected goal into ordered actionable steps and observable completion criteria. Plan only; do not execute or mark any step complete. Use the language of the selected idea.'
    model = None
    candidate = None
    reason = 'planning_unconfirmed'
    token = task_budget.begin(app,actor,claim)
    try:
        with app.database() as c:
            row = c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
            value = app.unseal(actor,KIND+ident,row['document'])
            if row['revision'] != revision or app.identify()!=actor or not app.account(c,actor).get('enabled'):
                raise ValueError('scope_changed')
            g = value['goal']
            current = dict(id=ident,revision=revision,title=g['title'],status=g['status'],steps=[])
        task_budget.capture_context()
        model = app.model_settings(actor,account,claim,task=claim,purpose='skill_selection')
        choice = goal_planning.plan(model,prompt,[],[current],[],source_context=value['text'])
        candidate = (choice or {}).get('goal')
        if not (candidate and goal_followup.valid(candidate) and candidate['action']=='plan'
                and candidate['id']==ident and candidate['revision']==revision
                and candidate['evidence'] in prompt and not candidate.get('step_updates')
                and not candidate.get('step_operations')):
            candidate = None
            reason = 'planning_needs_details'
    except task_budget.BudgetPause:
        candidate = None
        reason = 'budget_confirmation_required'
    except Exception:
        # A request may have reached the provider: no automatic retry.
        candidate = None
    finally:
        if model is not None: model.clear()
        task_budget.end(token)
    with app.database() as c:
        if app.identify()!=actor: raise app.Rejected('LOGIN_REQUIRED',401)
        row = c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
        if not row: raise app.Rejected('IDEA_NOT_FOUND',404)
        value = app.unseal(actor,KIND+ident,row['document'])
        if row['revision']==revision:
            if not app.account(c,actor).get('enabled'):
                candidate = None
                reason = 'account_disabled'
            if candidate:
                if not goal_followup.apply(app,c,actor,value['goal'].get('thread',''),claim,prompt,candidate):
                    candidate = None
                    reason = 'planning_needs_details'
                row = c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
                value = app.unseal(actor,KIND+ident,row['document'])
            value['goal']['planning'] = {'state':'ready' if candidate else 'needs_input','request':claim,'reason':'' if candidate else reason}
            goal_followup.save(app,c,actor,value)
            row = c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
        elif value.get('goal',{}).get('planning',{}).get('request')==claim:
            value['goal']['planning'] = {'state':'needs_input','request':claim,'reason':'goal_changed'}
            goal_followup.save(app,c,actor,value)
            row = c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
        return {'idea':projection(value) | {'revision':row['revision']}}
