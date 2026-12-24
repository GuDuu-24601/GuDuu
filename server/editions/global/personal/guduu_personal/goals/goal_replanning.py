# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in bounded background plan proposals; never execute a changed plan silently."""
import hashlib
import json
from guduu_personal.goals import goal_cadence
import time
import uuid
from guduu_personal.goals import goal_automation
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_notifications
from guduu_personal.catalog import capability_catalog
from guduu_personal.billing import task_budget


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_reasoning(actor TEXT,id TEXT,goal TEXT,revision TEXT,day INTEGER,state TEXT,document TEXT,PRIMARY KEY(actor,id))')


def settings(a):
    return {'enabled':bool(a.get('goal_reasoning',{}).get('enabled')),'revision':a.get('goal_reasoning',{}).get('revision',''),'daily_call_limit':1,'auto_revision_available':True,'auto_revision':a.get('goal_reasoning',{}).get('auto_revision') is True,'execution':'review_before_execution' if a.get('goal_reasoning',{}).get('auto_revision') else 'proposal_only','cost':'existing_model_budget'}


def configure(app,actor,body):
    if not {'action','revision','enabled'} <= set(body) <= {'action','revision','enabled','auto_revision'} or type(body['enabled']) is not bool or type(body.get('auto_revision',False)) is not bool or (body.get('auto_revision') and not body['enabled']):raise app.Rejected('INVALID_REQUEST')
    if body['enabled'] and not app.metering_available(actor):raise app.Rejected('BACKGROUND_METERING_REQUIRED',409)
    with app.database() as c:
        a=app.account(c,actor)
        if a['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
        a.update(goal_reasoning={'enabled':body['enabled'],'auto_revision':body.get('auto_revision',False),'revision':uuid.uuid4().hex},revision=uuid.uuid4().hex);app.save(c,actor,a)
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return {'goal_reasoning':settings(a)}


def allowed(app,c,actor,ident):
    r=c.execute('SELECT * FROM personal_goal_reasoning WHERE actor=? AND id=?',(actor,ident)).fetchone()
    if not r or r['state']!='claimed':return False
    a=app.account(c,actor);data=app.unseal(actor,'goal-reasoning:'+ident,r['document'])
    row,record=goal_automation.load(app,c,actor,r['goal'])
    from guduu_personal.catalog import launch_policy
    if record and launch_policy.goal_blocked(record['goal']):return False
    return bool(app.metering_available(actor) and a.get('enabled') and settings(a)['enabled'] and settings(a)['revision']==data['approval'] and row and row['revision']==r['revision'] and record['goal']['status']=='active')


def projection(app,c,actor):
    result=[]
    for r in c.execute("SELECT * FROM personal_goal_reasoning WHERE actor=? AND state IN ('proposed','needs_input','claimed') ORDER BY day DESC LIMIT 20",(actor,)):
        row,record=goal_automation.load(app,c,actor,r['goal'])
        if not row or row['revision']!=r['revision'] or record['goal']['status']!='active':continue
        from guduu_personal.catalog import launch_policy
        if launch_policy.goal_blocked(record['goal']):continue
        d=app.unseal(actor,'goal-reasoning:'+r['id'],r['document'])
        current=settings(app.account(c,actor))
        if not current['enabled'] or current['revision']!=d['approval']:continue
        if r['state']=='claimed' and time.time()-d['started']<300:continue
        result.append({'id':r['id'],'goal':r['goal'],'revision':r['revision'],'title':record['goal']['title'],'state':'needs_input' if r['state']=='claimed' else r['state'],'from_version':record['goal'].get('plan_version',1),'replaced_steps':[s['title'] for s in record['goal'].get('milestones',[]) if not s['completed']],'steps':(d.get('proposal') or {}).get('steps',[]),'reason':(d.get('proposal') or {}).get('evidence') or d.get('reason','')})
    return result


def tick(app,now=None):
    now=time.time() if now is None else now;day=int(now)//86400;work=None
    with app.database() as c:
        for actor, in c.execute('SELECT DISTINCT actor FROM personal_ideas').fetchall():
            if goal_cadence.chat_busy(c,actor,now):continue
            a=app.account(c,actor)
            if not a.get('enabled') or not settings(a)['enabled'] or not app.metering_available(actor):continue
            if c.execute('SELECT 1 FROM personal_goal_reasoning WHERE actor=? AND day=?',(actor,day)).fetchone():continue
            for row,record in goal_followup.rows(app,c,actor):
                g=record.get('goal')
                from guduu_personal.catalog import launch_policy
                if g and launch_policy.goal_blocked(g):continue
                if not g or g['status']!='active' or g.get('execution',{}).get('state')!='waiting_input':continue
                if g['execution'].get('reason') in ('user_step_required','confirm_goal_outcome','review_replanned_operations','plan_changed','action_limit','step_reopened'):continue
                # Pending or reviewable results must be resolved before replanning.
                runs=c.execute('SELECT state FROM personal_goal_runs WHERE actor=? AND goal=?',(actor,row['id'])).fetchall()
                if not any(r['state']=='failed' for r in runs) or any(r['state'] in ('dispatching','pending','polling','uncertain','suspended','awaiting_review') for r in runs):continue
                ident=hashlib.sha256((actor+row['id']+row['revision']).encode()).hexdigest()[:32]
                if c.execute('SELECT 1 FROM personal_goal_reasoning WHERE actor=? AND id=?',(actor,ident)).fetchone():continue
                data={'approval':settings(a)['revision'],'started':now}
                c.execute('INSERT INTO personal_goal_reasoning VALUES(?,?,?,?,?,?,?)',(actor,ident,row['id'],row['revision'],day,'claimed',app.seal(actor,'goal-reasoning:'+ident,data)))
                work=(actor,ident,row['id'],row['revision'],a,g,data);break
            if work:break
    if not work:return 0
    actor,ident,goal,revision,a,g,data=work;proposal=None;reason='model_result_unconfirmed'
    token=task_budget.begin(app,actor,ident);background=task_budget.background_scope.set(True)
    model=None
    try:
        with app.database() as c:
            if not allowed(app,c,actor,ident):raise ValueError('scope_changed')
        task_budget.capture_context()
        if len(json.dumps(g,ensure_ascii=False))>24000:raise ValueError('context_limit')
        model=app.model_settings(actor,a,ident,task=ident,purpose='skill_selection')
        # Only step metadata and a fixed failure summary are sent. Raw provider output,
        # user files and credentials are not interpolated into executable instructions.
        current={'id':goal,'revision':revision,'title':g['title'],'status':g['status'],'completion_criteria':g.get('completion_criteria',''),'steps':g.get('milestones',[]),'execution':g.get('execution')}
        text='Propose replacement unfinished steps after the verified operation failure. Explain in evidence which failed assumption requires the change and why the replacement steps address it. Preserve the goal completion criterion and completed evidence. Return a replan proposal only.'
        choice=app.conversation_judgment.choose(model,text,[],goals=[current],ideas=[],capabilities=capability_catalog.project(a))
        task_budget.ensure_dispatch()
        candidate=(choice or {}).get('goal')
        if candidate and goal_followup.valid(candidate) and candidate['action']=='replan' and candidate['id']==goal and candidate['revision']==revision and candidate.get('completion_criteria')==g.get('completion_criteria'):
            proposal=candidate;reason='review_proposed_plan'
    except task_budget.BudgetPause:reason='budget_confirmation_required'
    except Exception:pass
    finally:
        if model is not None:model.clear()
        task_budget.background_scope.reset(background);task_budget.end(token)
    with app.database() as c:
        valid=allowed(app,c,actor,ident)
        data.update(reason=reason,proposal=proposal if valid else None)
        state='proposed' if proposal and valid else 'needs_input' if valid else 'discarded'
        c.execute('UPDATE personal_goal_reasoning SET state=?,document=? WHERE actor=? AND id=?',(state,app.seal(actor,'goal-reasoning:'+ident,data),actor,ident))
        if state=='proposed' and settings(app.account(c,actor))['auto_revision']:
            # Only revise the plan for the failed run of the still-active grant.
            # Applying the revision revokes that grant before any new operation.
            grant,_=goal_automation.grant(app,c,actor,goal)
            failed_run=(g.get('execution') or {}).get('run')
            if grant and grant['enabled'] and c.execute(
                "SELECT 1 FROM personal_goal_runs WHERE actor=? AND goal=? AND id=? AND grant_id=? AND state='failed'",
                (actor,goal,failed_run,grant['id'])
            ).fetchone():
                applied=goal_followup.apply(app,c,actor,g.get('thread',''),'auto-replan:'+ident,proposal['evidence'],proposal)
                if applied:
                    c.execute("UPDATE personal_goal_reasoning SET state='accepted' WHERE actor=? AND id=?",(actor,ident))
        if valid:goal_notifications.enqueue(app,c,actor,'reasoning:'+ident,'review',goal=goal)
    return 1


def accept(app,actor,body):
    if set(body)!={'action','revision','proposal','consent'} or body['consent'] is not True or type(body['proposal']) is not str or len(body['proposal'])!=32 or type(body['revision']) is not str:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        r=c.execute("SELECT * FROM personal_goal_reasoning WHERE actor=? AND id=? AND state='proposed'",(actor,body['proposal'])).fetchone()
        if not r or r['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
        row,record=goal_automation.load(app,c,actor,r['goal'])
        if not row or row['revision']!=body['revision'] or record['goal']['status']!='active':raise app.Rejected('CHANGED',409)
        d=app.unseal(actor,'goal-reasoning:'+r['id'],r['document'])
        current=settings(app.account(c,actor))
        if not current['enabled'] or current['revision']!=d['approval'] or not app.metering_available(actor):
            raise app.Rejected('CHANGED',409)
        proposal=d['proposal']
        ident=goal_followup.apply(app,c,actor,record['goal'].get('thread',''),'plan-review:'+r['id'],proposal['evidence'],proposal)
        if not ident:raise app.Rejected('GOAL_EXECUTION_UNCONFIRMED',409)
        c.execute("UPDATE personal_goal_reasoning SET state='accepted' WHERE actor=? AND id=?",(actor,r['id']))
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return {'accepted':True,'goal':ident,'execution_authorized':False}
