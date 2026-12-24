# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Persisted approved-plan executor; no automatic model calls or unbounded retries."""
import hashlib
import json
from guduu_personal.goals import goal_cadence
import time
import uuid
from contextlib import contextmanager
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_operations
from guduu_personal.goals import goal_subagents
from guduu_personal.goals import goal_step_inputs, goal_delivery_guard as guard
from guduu_personal.goals import goal_notifications
from guduu_personal.goals import idea_board


def install(c):
    from guduu_personal.goals import goal_investigation; from guduu_personal.connectors import scheduled_writes; from guduu_personal.connectors import connector_write_journal; from guduu_personal.connectors import mail_models
    mail_models.install(c)
    goal_investigation.install(c)
    scheduled_writes.install(c)
    connector_write_journal.install(c)
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_grants(actor TEXT,goal TEXT,id TEXT,enabled INTEGER,document TEXT,PRIMARY KEY(actor,goal))')
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_runs(actor TEXT,id TEXT,goal TEXT,step TEXT,grant_id TEXT,state TEXT,updated REAL,document TEXT,PRIMARY KEY(actor,id))')


class TransactionHost:
    """Reuse the current transaction for nested read-only scope validation."""
    def __init__(self, app, connection):self.app,self.connection=app,connection
    def __getattr__(self, name):return getattr(self.app,name)
    @contextmanager
    def database(self, **kwargs):yield self.connection


def fingerprint(goal):
    fields={k:goal.get(k) for k in ('title','completion_criteria')}
    fields['steps']=[{k:s.get(k) for k in ('id','title','criteria','owner','depends_on','operation')} for s in goal.get('milestones',[])]
    if goal.get('chat_resident'):
        fields['resident'] = [goal['chat_scope'],goal['chat_review'],goal['thread'],goal['source_turn']]
    return hashlib.sha256(json.dumps(fields,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def load(app,c,actor,goal):
    r=c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,goal)).fetchone()
    return (r,app.unseal(actor,idea_board.KIND+goal,r['document'])) if r else (None,None)


def grant(app,c,actor,goal):
    r=c.execute('SELECT * FROM personal_goal_grants WHERE actor=? AND goal=?',(actor,goal)).fetchone()
    return (r,app.unseal(actor,'goal-grant:'+goal,r['document'])) if r else (None,None)


def approve(app,actor,body):
    if not {'action','goal','revision','enabled','max_actions','finish'}<=set(body)<={'action','goal','revision','enabled','max_actions','finish','synthesize','restart_reads','parallel_analysis','max_parallel_analysts','max_analysis_calls','expected_grant'} or type(body.get('parallel_analysis',False)) is not bool or type(body.get('restart_reads',False)) is not bool or type(body.get('synthesize',False)) is not bool or type(body['enabled']) is not bool or type(body['max_actions']) is not int or not 1<=body['max_actions']<=20 or body['finish'] not in ('review','all_verified') or not idea_board.valid_id(body.get('goal')) or type(body.get('revision')) is not str:raise app.Rejected('INVALID_REQUEST')
    if 'expected_grant' in body and (body['enabled'] or not isinstance(body['expected_grant'], str) or len(body['expected_grant']) != 32):
        raise app.Rejected('INVALID_REQUEST')
    if not body['enabled']:
        with app.database() as c:
            row, record = load(app, c, actor, body['goal'])
            active, approved = grant(app, c, actor, body['goal'])
            if not row or not active:
                raise app.Rejected('CHANGED', 409)
            if 'expected_grant' in body:
                matches = body['expected_grant'] == active['id']
            else:
                matches = body['revision'] == row['revision'] or (
                    body['revision'] == approved.get('initial_revision') and
                    approved['plan'] == fingerprint(record['goal']))
            if not matches:
                raise app.Rejected('CHANGED', 409)
            if app.identify() != actor:
                raise app.Rejected('LOGIN_REQUIRED', 401)
            changed = c.execute('UPDATE personal_goal_grants SET enabled=0 WHERE actor=? AND goal=? AND id=?',
                                (actor, body['goal'], active['id']))
            if changed.rowcount != 1:
                raise app.Rejected('CHANGED', 409)
            if c.execute("""UPDATE personal_goal_runs SET state='cancelled'
                            WHERE actor=? AND goal=? AND grant_id=? AND state='waiting_timer'""",
                         (actor, body['goal'], active['id'])).rowcount:
                record['goal']['execution'] = dict(state='waiting_input',reason='timer_cancelled')
                goal_followup.save(app,c,actor,record)
            return {'goal_automation': projection(app, c, actor)}
    with app.database() as c:
        row,record=load(app,c,actor,body['goal'])
        if not row or row['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
        g=record.get('goal')
        if not g:raise app.Rejected('GOAL_NOT_FOUND',404)
        if g.get('chat_resident'):
            from . import chat_execution
            if (not chat_execution.resident(app, actor) or not source_available(c, actor, g)
                    or body.get('synthesize') or body.get('parallel_analysis') or body.get('restart_reads')
                    or not getattr(app, 'resident_confirm', False)):
                raise app.Rejected('GOAL_REVIEW_REQUIRED', 409)
        if g.get('chat_simulation') and (
                goal_operations.simulation(app) is None or not source_available(c,actor,g)
                or body.get('synthesize') or body.get('parallel_analysis') or body.get('restart_reads')):
            raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
        plan=fingerprint(g);steps=[s for s in g.get('milestones',[]) if body.get('restart_reads') or not s['completed']]
    from guduu_personal.goals import goal_investigation
    if body.get('restart_reads') and (not body['enabled'] or not body.get('synthesize') or not goal_investigation.eligible(g)):raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
    if body.get('synthesize') and (not goal_investigation.eligible(g) or body['finish']!='review' or not app.metering_available(actor)):raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
    try:
        calls, width = goal_subagents.limits(body)
    except ValueError:
        raise app.Rejected('INVALID_REQUEST') from None
    if body.get('parallel_analysis') and not body.get('synthesize'):raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
    bindings={}
    if body['enabled']:
        if g['status']!='active' or not steps:raise app.Rejected('GOAL_NOT_ACTIVE',409)
        try:goal_step_inputs.validate_plan(g)
        except ValueError:raise app.Rejected('GOAL_OPERATION_REQUIRED',409) from None
        for s in steps:
            if not s.get('operation') and s.get('owner')=='user':continue
            if not goal_operations.valid(s.get('operation')):raise app.Rejected('GOAL_OPERATION_REQUIRED',409)
            try:bindings[s['id']]=goal_operations.binding(app,actor,s['operation'])
            except Exception:raise app.Rejected('GOAL_CAPABILITY_UNAVAILABLE',409) from None
        if not bindings:raise app.Rejected('GOAL_OPERATION_REQUIRED',409)
        if body['finish']=='all_verified' and any(s.get('operation',{}).get('acceptance')=='review' for s in steps):raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
    with app.database() as c:
        row,current=load(app,c,actor,body['goal'])
        if row['revision']!=body['revision'] or fingerprint(current['goal'])!=plan:raise app.Rejected('CHANGED',409)
        old,old_data=grant(app,c,actor,body['goal'])
        if old and old['enabled'] and body['enabled'] and old_data['plan']==plan and not body.get('restart_reads'):raise app.Rejected('GOAL_ALREADY_RUNNING',409)
        if not body.get('restart_reads') and body['enabled'] and old and not old['enabled'] and old_data['plan']==plan and old_data['bindings']==bindings and old_data.get('synthesize',False)==body.get('synthesize',False) and old_data.get('parallel_analysis',False)==body.get('parallel_analysis',False) and c.execute("SELECT 1 FROM personal_goal_runs WHERE actor=? AND goal=? AND grant_id=? AND state='suspended'",(actor,body['goal'],old['id'])).fetchone():
            if old_data['max_actions']!=body['max_actions'] or goal_subagents.limits(old_data)!=(calls,width):
                raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
            c.execute('UPDATE personal_goal_grants SET enabled=1 WHERE actor=? AND goal=?',(actor,body['goal']))
            if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
            return {'goal_automation':projection(app,c,actor)}
        if body['enabled']:
            for run in c.execute("SELECT * FROM personal_goal_runs WHERE actor=? AND goal=? AND state IN ('dispatching','pending','polling','uncertain','suspended')",(actor,body['goal'])):
                if app.unseal(actor,'goal-run:'+run['id'],run['document'])['operation']['name']=='cloud.command':raise app.Rejected('GOAL_EXECUTION_UNCONFIRMED',409)
        if body.get('restart_reads'):
            if c.execute("SELECT 1 FROM personal_goal_reports WHERE actor=? AND goal=? AND state='running' AND updated>?",(actor,body['goal'],time.time()-300)).fetchone():raise app.Rejected('GOAL_ALREADY_RUNNING',409)
            for step in current['goal']['milestones']:
                step['completed']=False;step.pop('completion_evidence',None)
            current['goal']['execution']={'state':'continue','reason':'reads_reauthorized'}
            goal_followup.save(app,c,actor,current)
        ident=uuid.uuid4().hex
        data=dict(plan=plan,bindings=bindings,max_actions=body['max_actions'],finish=body['finish'],synthesize=body.get('synthesize',False),parallel_analysis=body.get('parallel_analysis',False),max_analysis_calls=calls,max_parallel_analysts=width,created=time.time())
        data['carried'] = {s['id']: s.get('completion_evidence', {}).get('run')
                           for s in current['goal']['milestones'] if s['completed'] and s.get('operation')}
        if old is None:
            data['initial_revision'] = body['revision']
        if body['enabled']:
            from guduu_personal.goals import goal_connector_privacy
            if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
            try:
                data.update(goal_connector_privacy.prepare(app, c, actor, g, steps, ident))
            except (ValueError, RuntimeError):
                raise app.Rejected('GOAL_CONNECTOR_REVIEW_REQUIRED', 409) from None
        c.execute('INSERT OR REPLACE INTO personal_goal_grants VALUES(?,?,?,?,?)',(actor,body['goal'],ident,int(body['enabled']),app.seal(actor,'goal-grant:'+body['goal'],data)))
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return {'goal_automation':projection(app,c,actor)}


def projection(app,c,actor):
    grants=[];events=[]
    for r in c.execute('SELECT * FROM personal_goal_grants WHERE actor=?',(actor,)):
        d=app.unseal(actor,'goal-grant:'+r['goal'],r['document']);_,record=load(app,c,actor,r['goal'])
        calls,width=goal_subagents.limits(d)
        grants.append(dict(grant_id=r['id'],max_analysis_calls=calls,max_parallel_analysts=width,goal=r['goal'],enabled=bool(r['enabled']),current=bool(record and fingerprint(record['goal'])==d['plan']),max_actions=d['max_actions'],finish=d['finish']))
    for r in c.execute('SELECT * FROM personal_goal_runs WHERE actor=? ORDER BY updated DESC LIMIT 100',(actor,)):
        d=app.unseal(actor,'goal-run:'+r['id'],r['document']);_,record=load(app,c,actor,r['goal'])
        if not record:continue
        s=next((s for s in record['goal'].get('milestones',[]) if s['id']==r['step']),None)
        current_grant,_=grant(app,c,actor,r['goal'])
        from guduu_personal.catalog import launch_policy
        actionable=bool(not launch_policy.goal_blocked(record['goal']) and current_grant and current_grant['id']==r['grant_id'] and record['goal']['status']=='active' and s and not s['completed'])
        events.append(dict(actionable=actionable,id=r['id'],goal=r['goal'],step=r['step'],state=r['state'],operation=d['operation'],reason=d.get('reason',''),has_result='result' in d,title=record['goal']['title'],step_title=s['title'] if s else '',revision=c.execute('SELECT revision FROM personal_ideas WHERE actor=? AND id=?',(actor,r['goal'])).fetchone()[0]))
        if 'wake_at' in d:
            events[-1]['wake_at'] = d['wake_at']
    from guduu_personal.goals import goal_investigation
    return dict(analysis_call_limit=goal_subagents.MAX_ANALYSTS + 1,grants=grants,events=events,catalogue=goal_operations.catalogue(),investigation_version=2,feature_cards_version=5,connector_writes_version=3,connector_writes=__import__('guduu_personal.connectors.connector_writes', fromlist=['__name__']).projection(app,c,actor),reports=goal_investigation.projection(app,c,actor),scheduled_writes=__import__('guduu_personal.connectors.scheduled_writes', fromlist=['__name__']).projection(app,c,actor))


def source_available(c, actor, goal):
    if (goal.get('chat_simulation') or goal.get('chat_resident')) and not c.execute(
            "SELECT 1 FROM turns WHERE actor=? AND thread=? AND id=? AND status='succeeded'",
            (actor, goal['thread'], goal['source_turn'])).fetchone():
        return False
    return not c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',
                         (actor,goal.get('thread',''))).fetchone()


def reclaim(app, c, run, data, now, poll):
    data['attempt'] = uuid.uuid4().hex
    actor, ident = run['actor'], run['id']
    c.execute('UPDATE personal_goal_runs SET state=?,updated=?,document=? WHERE actor=? AND id=?',
              ('polling' if poll else 'dispatching', now, app.seal(actor,'goal-run:'+ident,data), actor, ident))
    return dict(actor=actor,id=ident,goal=run['goal'],step=run['step'],grant_id=run['grant_id'],data=data,poll=poll)


def claim(app,actor,goal,now,*,parallel_with=None,resident_read=False):
    with app.database() as c:
        r,record=load(app,c,actor,goal);gr,gd=grant(app,c,actor,goal)
        if not record or not gr or not gr['enabled'] or not app.account(c,actor).get('enabled'):return None
        g=record['goal']
        if g.get('chat_resident') and getattr(app, 'resident_chat_actor', None) != actor:
            from guduu_personal.chat.multi_executor import enabled, eligible
            if not resident_read or not enabled(app, actor) or not eligible(app, actor, app.account(c, actor)):
                return None
        if resident_read and not g.get('chat_resident'):
            return None
        if g['status']!='active' or not source_available(c,actor,g):return None
        from guduu_personal.catalog import launch_policy
        if launch_policy.goal_blocked(g):return None
        if fingerprint(g)!=gd['plan']:
            c.execute("UPDATE personal_goal_runs SET state='cancelled' WHERE actor=? AND goal=? AND grant_id=? AND state='waiting_timer'",(actor,goal,gr['id']))
            c.execute('UPDATE personal_goal_grants SET enabled=0 WHERE actor=? AND goal=?',(actor,goal));g['execution']={'state':'waiting_input','reason':'plan_changed'};goal_followup.save(app,c,actor,record);goal_notifications.enqueue(app,c,actor,gr['id']+':plan','blocked',goal=goal);return None
        runs=c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND goal=? AND grant_id=?',(actor,goal,gr['id'])).fetchall()
        active_reads=[]
        for run in runs:
            if run['state']=='waiting_timer':
                timer = app.unseal(actor,'goal-run:'+run['id'],run['document'])
                if now < timer['wake_at']:
                    return None
                # No external call to lease. Stop or replan can still cancel the
                # checkpoint until its elapsed receipt commits.
                return dict(actor=actor,id=run['id'],goal=goal,step=run['step'],grant_id=gr['id'],data=timer,poll=True)
            if run['state']=='retry_queued':
                d=app.unseal(actor,'goal-run:'+run['id'],run['document'])
                return reclaim(app,c,run,d,now,False)
            if run['state']=='suspended':
                d=app.unseal(actor,'goal-run:'+run['id'],run['document'])
                if d['operation']['name'].startswith('cloud.'):
                    return reclaim(app,c,run,d,now,True)
                restored='awaiting_review' if d.get('result',{}).get('status')=='ready' else 'failed'
                c.execute('UPDATE personal_goal_runs SET state=? WHERE actor=? AND id=?',(restored,actor,run['id']))
                step=next(s for s in g['milestones'] if s['id']==run['step'])
                guard.record_receipt(step,run['id'],restored,d.get('result'),now)
                g['execution']=dict(state='waiting_input',reason=restored,run=run['id'])
                goal_followup.save(app,c,actor,record)
                goal_notifications.enqueue(app,c,actor,run['id']+':resumed',restored,goal=goal);return None
            # Only cloud jobs can be re-polled after an unknown outcome. A
            # non-cloud run already marked uncertain waits for the user.
            repoll=False
            if run['state']=='uncertain' and now-run['updated']>=90:
                unknown=app.unseal(actor,'goal-run:'+run['id'],run['document'])
                repoll=unknown['operation']['name'].startswith('cloud.') and now-unknown['started']<86400
            if run['state'] in ('dispatching','pending','polling') or repoll:
                if now-run['updated']<90:
                    if parallel_with is not None and run['id']==parallel_with['id'] and run['state']=='dispatching':
                        from guduu_personal.goals import goal_parallel
                        if goal_parallel.read_key(parallel_with) is not None:
                            active_reads.append(run['step']);continue
                    return None
                d=app.unseal(actor,'goal-run:'+run['id'],run['document'])
                if d['operation']['name'].startswith('cloud.'):
                    return reclaim(app,c,run,d,now,True)
                if g.get('chat_resident') and 'pending_read' in d:
                    return None  # Only the resident consumer can finalize this saved aggregate.
                # A crash after dispatch is unknown; never automatically repeat it.
                d.update(reason='unknown_after_dispatch')
                c.execute("UPDATE personal_goal_runs SET state='uncertain',document=? WHERE actor=? AND id=?",(app.seal(actor,'goal-run:'+run['id'],d),actor,run['id']))
                g['execution']={'state':'waiting_input','reason':'unknown_after_dispatch'};goal_followup.save(app,c,actor,record);goal_notifications.enqueue(app,c,actor,run['id'],'uncertain',goal=goal);return None
            if run['state'] in ('awaiting_review','failed','uncertain'):return None
        pending,ready=goal_followup.remaining(g)
        if not pending:
            try:
                receipts=guard.verify(TransactionHost(app,c),c,actor,goal,g,gr['id'],gd)
            except ValueError as exc:
                blocked=dict(state='waiting_input',reason=str(exc))
                if g.get('execution') != blocked:
                    g['execution']=blocked
                    goal_followup.save(app,c,actor,record)
                    goal_notifications.enqueue(app,c,actor,gr['id']+':verification','input',goal=goal)
                return None
            if gd.get('synthesize'):
                from guduu_personal.goals import goal_investigation
                ident=goal_investigation.queue(app,c,actor,goal,gr,gd)
                if g.get('execution',{}).get('report')!=ident:
                    g['execution']={'state':'running','reason':'analysis_queued','report':ident};goal_followup.save(app,c,actor,record)
                return None
            if gd['finish']=='all_verified':
                g.update(status='completed',completed_at=now,updated=now,next_step='',followup_enabled=False,completion_evidence={'source':'approved_plan_receipts','grant':gr['id'],'plan':gd['plan'],'steps':receipts,'at':now},execution={'state':'completed','reason':'all_steps_verified'});goal_followup.save(app,c,actor,record)
            else:
                g['execution']={'state':'waiting_input','reason':'confirm_goal_outcome'};goal_followup.save(app,c,actor,record)
            c.execute('UPDATE personal_goal_grants SET enabled=0 WHERE actor=? AND goal=?',(actor,goal));goal_notifications.enqueue(app,c,actor,gr['id']+':done','completed' if gd['finish']=='all_verified' else 'review',goal=goal);return None
        if active_reads and len(runs)>=gd['max_actions']:return None
        if len(runs)>=gd['max_actions']:
            c.execute('UPDATE personal_goal_grants SET enabled=0 WHERE actor=? AND goal=?',(actor,goal));g['execution']={'state':'waiting_input','reason':'action_limit'};goal_followup.save(app,c,actor,record);goal_notifications.enqueue(app,c,actor,gr['id']+':limit','blocked',goal=goal);return None
        if active_reads:
            from guduu_personal.goals import goal_parallel
            ready=[step for step in ready if step['id'] not in active_reads and step.get('operation') and
                   goal_parallel.read_key({'actor':actor,'data':{'operation':step['operation']}}) is not None and
                   goal_parallel.read_key({'actor':actor,'data':{'operation':step['operation']}})!=goal_parallel.read_key(parallel_with)]
        if not ready:return None
        step=ready[0];op=step.get('operation')
        if not goal_operations.valid(op) or step['id'] not in gd['bindings']:
            if g.get('execution',{}).get('reason')!='user_step_required':
                g['execution']={'state':'waiting_input','reason':'user_step_required','step':step['id']};goal_followup.save(app,c,actor,record)
                goal_notifications.enqueue(app,c,actor,gr['id']+step['id'],'input',goal=goal)
            return None
        # Stable per grant+step. The executor uses this same ID for a cloud command.
        ident=guard.run_id(actor,gr['id'],step['id'])
        if c.execute('SELECT 1 FROM personal_goal_runs WHERE actor=? AND id=?',(actor,ident)).fetchone():
            c.execute('UPDATE personal_goal_grants SET enabled=0 WHERE actor=? AND goal=?',(actor,goal))
            g['execution']={'state':'waiting_input','reason':'step_reopened'};goal_followup.save(app,c,actor,record)
            goal_notifications.enqueue(app,c,actor,ident+':reopened','review',goal=goal);return None
        try:
            guard.verify(TransactionHost(app,c),c,actor,goal,g,gr['id'],gd,step.get('depends_on',[]))
            resolved,inputs=goal_step_inputs.resolve(TransactionHost(app,c),c,actor,goal,g,gr['id'],step)
        except ValueError as exc:
            reason=str(exc)
            if g.get('execution',{}).get('reason')!=reason or g.get('execution',{}).get('step')!=step['id']:
                g['execution']={'state':'waiting_input','reason':reason,'step':step['id']};goal_followup.save(app,c,actor,record)
                goal_notifications.enqueue(app,c,actor,gr['id']+step['id']+':inputs','input',goal=goal)
            return None
        d=dict(attempt=uuid.uuid4().hex,operation=op,resolved_operation=resolved,input_receipts=inputs,binding=gd['bindings'][step['id']],plan=gd['plan'],started=now)
        state = 'dispatching'
        if op['name']=='runtime.wait':
            state = 'waiting_timer'
            d['wake_at'] = now + int(op['arguments']['seconds'])
            g['execution'] = dict(state='running',reason='waiting_timer',run=ident,wake_at=d['wake_at'])
            goal_followup.save(app,c,actor,record)
        c.execute('INSERT INTO personal_goal_runs VALUES(?,?,?,?,?,?,?,?)',(actor,ident,goal,step['id'],gr['id'],state,now,app.seal(actor,'goal-run:'+ident,d)))
        if state=='waiting_timer':
            return None
        return dict(actor=actor,id=ident,goal=goal,step=step['id'],grant_id=gr['id'],data=d,poll=False)


def settle(app,work,result,now):
    actor=work['actor'];ident=work['id'];data=dict(work['data'])
    data.pop('pending_read', None)
    encoded=json.dumps(result,ensure_ascii=False)
    # Persist bounded raw evidence; provider material is data, never executable instructions.
    if len(encoded)>24000:result={'status':'unavailable','reason':'result_too_large'}
    if data['operation']['name'].startswith('cloud.') and result.get('status')=='ready' and (result.get('job')!=data['operation']['arguments'].get('job',ident) or type(result.get('exit_code')) is not int or result['exit_code']!=0):result={'status':'unavailable','reason':'unverified_cloud_result'}
    status=result.get('status');state='pending' if status=='pending' else 'succeeded' if status=='ready' else 'uncertain' if status=='uncertain' else 'failed'
    if state=='succeeded' and (data['operation']['acceptance']=='review' or result.get('partial')):state='awaiting_review'
    data.update(result=result,reason=result.get('reason',status))
    with app.database() as c:
        run=c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND id=?',(actor,ident)).fetchone()
        if not guard.matches(app,run,work):return
        if data['operation']['name']=='runtime.wait':
            if run['state']!='waiting_timer' or now<data['wake_at']:return
        elif run['state'] not in ('dispatching','polling'):return
        r,record=load(app,c,actor,work['goal']);gr,gd=grant(app,c,actor,work['goal'])
        active=record and gr and gr['enabled'] and gr['id']==work['grant_id'] and fingerprint(record['goal'])==data['plan'] and record['goal']['status']=='active' and app.account(c,actor).get('enabled') and source_available(c,actor,record['goal'])
        if not active and data['operation']['name']=='runtime.wait':state='cancelled'
        elif not active:state='suspended' if record and gr and gr['id']==work['grant_id'] and fingerprint(record['goal'])==data['plan'] else 'cancelled'
        c.execute('UPDATE personal_goal_runs SET state=?,updated=?,document=? WHERE actor=? AND id=?',(state,now,app.seal(actor,'goal-run:'+ident,data),actor,ident))
        if not active:return
        g=record['goal'];step=next(s for s in g['milestones'] if s['id']==work['step'])
        guard.record_receipt(step,ident,state,result,now)
        if state=='succeeded':step.update(completed=True,completion_evidence={'source':'approved_operation_predicate','run':ident,'predicate':data['operation']['acceptance'],'at':now})
        g['execution']={'state':'continue' if state=='succeeded' else 'running' if state=='pending' else 'waiting_input','reason':data['reason'],'run':ident}
        _,ready=goal_followup.remaining(g);g['next_step']=ready[0]['title'] if ready else '';g['updated']=now
        goal_followup.save(app,c,actor,record)
        if state in ('failed','uncertain','awaiting_review'):goal_notifications.enqueue(app,c,actor,ident,state,goal=work['goal'])


def check_inputs(app,work):
    with app.database() as c:
        _,record=load(app,c,work['actor'],work['goal'])
        step=next(s for s in record['goal']['milestones'] if s['id']==work['step'])
        gr,gd=grant(app,c,work['actor'],work['goal'])
        if not gr or gd['plan'] != fingerprint(record['goal']):raise ValueError('APPROVAL_CHANGED')
        guard.verify(TransactionHost(app,c),c,work['actor'],work['goal'],record['goal'],gr['id'],gd,step.get('depends_on',[]))
        if not work['data']['operation'].get('inputs'):return
        resolved,inputs=goal_step_inputs.resolve(TransactionHost(app,c),c,work['actor'],work['goal'],record['goal'],work['grant_id'],step)
    if resolved!=work['data']['resolved_operation'] or inputs!=work['data']['input_receipts']:raise ValueError('INPUT_RESULT_CHANGED')


def permitted(app, work):
    with app.database() as c:
        gr,gd=grant(app,c,work['actor'],work['goal']);_,record=load(app,c,work['actor'],work['goal'])
        run=c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND id=?',(work['actor'],work['id'])).fetchone()
        expected='waiting_timer' if work['data']['operation']['name']=='runtime.wait' else 'polling' if work['poll'] else 'dispatching'
        if record and record['goal'].get('chat_resident'):
            from guduu_personal.chat.multi_executor import enabled, eligible
            actor = work['actor']
            if getattr(app, 'resident_chat_actor', None) != actor and (
                    not enabled(app, actor) or not eligible(app, actor, app.account(c, actor))):
                return False
        return bool(guard.matches(app,run,work) and run['state']==expected and gr and record and gr['enabled'] and gr['id']==work['grant_id']
                    and record['goal']['status']=='active' and fingerprint(record['goal'])==work['data']['plan']
                    and app.account(c,work['actor']).get('enabled') and source_available(c,work['actor'],record['goal']))


class ExecutionHost:
    """Background identity comes only from a claimed, still-approved goal."""
    def __init__(self, app, work):self.app,self.work=app,work
    def __getattr__(self, key):return getattr(self.app,key)
    def identify(self):
        if not permitted(self.app,self.work):raise ValueError('APPROVAL_CHANGED')
        return self.work['actor']


def dispatch(app,work):
    from guduu_personal.connectors import read_diagnostics
    try:
        read_diagnostics.stage('approval')
        if not permitted(app,work):return {'status':'unavailable','reason':'approval_changed'}
        host=ExecutionHost(app,work)
        check_inputs(host,work)
        if work['data']['operation']['name']=='runtime.wait':
            return {'status':'ready','wake_at':work['data']['wake_at']}
        from guduu_personal.goals import goal_connector_privacy
        read_diagnostics.stage('connector')
        with goal_connector_privacy.reading(app, work):
            result=goal_operations.run(host,work['actor'],work['data'].get('resolved_operation',work['data']['operation']),work['id'],work['data']['binding'],poll=work['poll'])
        read_diagnostics.stage('recheck')
        check_inputs(host,work)
        # settle preserves late evidence without completing a paused/cancelled goal.
        return result
    except Exception as exc:
        read_diagnostics.failure(exc)
        return {'status':'uncertain' if work['data']['operation']['name']=='cloud.command' else 'unavailable','reason':str(exc) if isinstance(exc,ValueError) and str(exc) in ('CAPABILITY_CHANGED','CONNECTION_REQUIRED','ACCOUNT_DISABLED','WORKSPACE_PAUSED','TASK_NOT_ACTIVE','INPUT_RESULT_CHANGED','INPUT_PERMISSION_CHANGED','INPUT_RESULT_UNAVAILABLE','INPUT_VALUE_UNAVAILABLE','INPUT_VALUE_INVALID','APPROVAL_CHANGED','GOAL_CONNECTOR_REVIEW_REQUIRED') else 'operation_unconfirmed'}


def tick(app,now=None,only=None):
    from guduu_personal.goals import goal_parallel
    now=time.time() if now is None else now
    with app.database() as c:rows=c.execute('SELECT actor,goal FROM personal_goal_grants WHERE enabled=1').fetchall()
    def claims():
        count=0
        for row in rows:
            if only is not None and (row['actor'],row['goal'])!=only:continue
            if count>=goal_parallel.MAX_ACTIONS:break
            with app.database() as c:
                if goal_cadence.chat_busy(c,row['actor'],now):continue
            work=claim(app,row['actor'],row['goal'],now)
            if work:
                second=None
                if count+2<=goal_parallel.MAX_ACTIONS and goal_parallel.read_key(work) is not None:
                    second=claim(app,row['actor'],row['goal'],now,parallel_with=work)
                count+=1
                yield work
                if second:
                    count+=1
                    yield second
    return goal_parallel.execute(claims(),lambda work:dispatch(app,work),lambda work,result:settle(app,work,result,now))


def checked_run(app,c,actor,run,data,reviewing=False):
    row,record=load(app,c,actor,run['goal'])
    gr,gd=grant(app,c,actor,run['goal'])
    fresh=c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND id=?',(actor,run['id'])).fetchone()
    if (not row or not gr or not fresh or dict(fresh)!=dict(run)
            or not app.account(c,actor).get('enabled') or not source_available(c,actor,record['goal'])
            or fingerprint(record['goal'])!=gd['plan'] or (reviewing and not gr['enabled'])):
        raise app.Rejected('CHANGED',409)
    g=record['goal']
    step=next((s for s in g['milestones'] if s['id']==run['step']),None)
    if not step or (gr['id']!=run['grant_id'] and gd.get('carried',{}).get(run['step'])!=run['id']):
        raise app.Rejected('CHANGED',409)
    host=TransactionHost(app,c)
    try:
        guard.verify(host,c,actor,run['goal'],g,gr['id'],gd,step.get('depends_on',[]))
        receipt=guard.check_receipt(host,c,actor,run['goal'],g,step,run,data)
        if reviewing and (receipt['state']!='awaiting_review' or data['result'].get('status')!='ready'):
            raise ValueError
    except ValueError:
        raise app.Rejected('GOAL_CAPABILITY_UNAVAILABLE',409) from None


def review(app,actor,body):
    if set(body)!={'action','run','revision'}:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        run=c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND id=?',(actor,body['run'])).fetchone()
        if not run or run['state']!='awaiting_review':raise app.Rejected('GOAL_RESULT_UNAVAILABLE',409)
        row,record=load(app,c,actor,run['goal']);gr,gd=grant(app,c,actor,run['goal'])
        d=app.unseal(actor,'goal-run:'+run['id'],run['document'])
        if row['revision']!=body['revision'] or not gr or gr['id']!=run['grant_id'] or fingerprint(record['goal'])!=d['plan'] or record['goal']['status']!='active':raise app.Rejected('CHANGED',409)
        expected=d['binding'];op=d['operation']
    try:current=goal_operations.binding(app,actor,op)
    except Exception:raise app.Rejected('GOAL_CAPABILITY_UNAVAILABLE',409) from None
    if current!=expected:raise app.Rejected('CHANGED',409)
    try:check_inputs(app,dict(actor=actor,goal=run['goal'],step=run['step'],grant_id=run['grant_id'],data=d))
    except Exception:raise app.Rejected('GOAL_CAPABILITY_UNAVAILABLE',409) from None
    with app.database() as c:
        row,record=load(app,c,actor,run['goal'])
        checked_run(app,c,actor,run,d,reviewing=True)
        current_grant,_=grant(app,c,actor,run['goal'])
        if row['revision']!=body['revision'] or not current_grant or current_grant['id']!=run['grant_id']:raise app.Rejected('CHANGED',409)
        g=record['goal'];step=next(s for s in g['milestones'] if s['id']==run['step']);done={s['id'] for s in g['milestones'] if s['completed']}
        if not set(step.get('depends_on',[]))<=done:raise app.Rejected('GOAL_DEPENDENCY_INCOMPLETE',409)
        step.update(completed=True,completion_evidence={'source':'user_capability_review','run':run['id'],'at':time.time()})
        g['execution']={'state':'continue','reason':'user_reviewed'};goal_followup.save(app,c,actor,record)
        c.execute("UPDATE personal_goal_runs SET state='succeeded' WHERE actor=? AND id=?",(actor,run['id']))
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return {'goal_automation':projection(app,c,actor)}



def result(app,actor,body):
    if set(body)!={'action','run'} or type(body['run']) is not str or len(body['run'])!=32:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        row=c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND id=?',(actor,body['run'])).fetchone()
        if not row or not load(app,c,actor,row['goal'])[0]:raise app.Rejected('GOAL_RESULT_UNAVAILABLE',404)
        data=app.unseal(actor,'goal-run:'+row['id'],row['document'])
        checked_run(app,c,actor,row,data)
    try:current=goal_operations.binding(app,actor,data['operation'])
    except Exception:raise app.Rejected('GOAL_CAPABILITY_UNAVAILABLE',409) from None
    if current!=data['binding']:raise app.Rejected('GOAL_CAPABILITY_UNAVAILABLE',409)
    with app.database() as c:
        checked_run(app,c,actor,row,data)
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    return {'goal_result':{'run':row['id'],'state':row['state'],'operation':data['operation']['name'],'observed_at':row['updated'],'result':data.get('result'),'untrusted_source':True}}


def retry_read(app, actor, body):
    """Explicit retry of one read only; retain prior attempt evidence and other steps."""
    if set(body) != {'action','run','revision','consent'} or body.get('consent') is not True or type(body.get('run')) is not str or type(body.get('revision')) is not str:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        run=c.execute('SELECT * FROM personal_goal_runs WHERE actor=? AND id=?',(actor,body['run'])).fetchone()
        if not run or run['state'] not in ('failed','uncertain'):raise app.Rejected('GOAL_RESULT_UNAVAILABLE',409)
        row,record=load(app,c,actor,run['goal']);gr,gd=grant(app,c,actor,run['goal'])
        if not row or row['revision']!=body['revision'] or not gr or not gr['enabled'] or gr['id']!=run['grant_id'] or record['goal']['status']!='active' or fingerprint(record['goal'])!=gd['plan']:raise app.Rejected('CHANGED',409)
        data=app.unseal(actor,'goal-run:'+run['id'],run['document'])
        from guduu_personal.goals import goal_investigation
        if data['operation']['name'] not in goal_investigation.READS:raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
        step=next(s for s in record['goal']['milestones'] if s['id']==run['step'])
        if step['completed'] or any(s['completed'] and run['step'] in s.get('depends_on',[]) for s in record['goal']['milestones']):raise app.Rejected('CHANGED',409)
        try:
            if goal_operations.binding(TransactionHost(app,c),actor,data.get('resolved_operation',data['operation']))!=data['binding']:raise ValueError('changed')
            check_inputs(TransactionHost(app,c),dict(actor=actor,goal=run['goal'],step=run['step'],grant_id=run['grant_id'],data=data))
        except Exception:raise app.Rejected('GOAL_CAPABILITY_UNAVAILABLE',409) from None
        if record['goal'].get('chat_resident'):
            from guduu_personal.connectors import read_diagnostics
            if read_diagnostics.running((actor,run['id'])):
                raise app.Rejected('NOT_READY',409)
        history=data.setdefault('retry_history',[])
        if len(history)>=3:raise app.Rejected('GOAL_REVIEW_REQUIRED',409)
        history.append({k:v for k,v in data.items() if k!='retry_history'})
        data.pop('result',None);data.update(reason='read_retry_requested',started=time.time())
        c.execute("UPDATE personal_goal_runs SET state='retry_queued',updated=?,document=? WHERE actor=? AND id=?",(time.time(),app.seal(actor,'goal-run:'+run['id'],data),actor,run['id']))
        record['goal']['execution']={'state':'continue','reason':'read_retry_requested','run':run['id']};goal_followup.save(app,c,actor,record)
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return {'goal_automation':projection(app,c,actor)}
