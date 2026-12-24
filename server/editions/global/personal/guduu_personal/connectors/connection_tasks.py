# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable, owner-scoped connector read tasks; OAuth recovery never replays a chat turn.

Only an explicit current-request connector read route creates this bounded task.
Reads never send, delete or mark mail read. Analysis uses the existing metered model path.
"""
import re
import json
import time
import uuid
from guduu_personal.connectors import google_connection
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_automation
from guduu_personal.goals import idea_board
from guduu_personal.goals import task_delivery
from guduu_personal.connectors import connector_task_adapter as adapters
from guduu_personal.connectors import mail_models
from guduu_personal.privacy import connector_review, privacy_boundary, privacy_tasks, privacy_pairing


def inbox_request(text, judgment):
    """Resolve explicit current-message reads and the two supported router fields."""
    from guduu_personal.catalog import launch_policy
    connection = judgment.get('connection', 'none')
    # Never open a check the release cannot finish; the reply explains availability.
    service = {'gmail_connect': 'gmail', 'x_status': 'x'}.get(connection, connection)
    if service in ('gmail', 'x') and not launch_policy.service_allowed(service):
        connection = 'none'
    if not launch_policy.service_allowed('gmail'):
        return connection
    explicit = re.fullmatch(
        r'(?:\u8bf7|請)?(?:\u5e2e我|幫我)?(?:\u68c0查|檢查|查看|看看|看)(?:一下|下)?(?:我的|我)?(?:\u90ae箱|郵箱|收件箱|\u90ae件|郵件)(?:\u5417|嗎)?[。？！?!]?',
        text.strip())
    if explicit or (connection == 'none' and judgment.get('read_services') == ['gmail']):
        return 'gmail'
    return connection


def prepare(app, actor, thread, turn, text, request):
    from guduu_personal.catalog import launch_policy
    if request not in adapters.SERVICES or not launch_policy.service_allowed(request):
        return None
    ident = str(uuid.uuid5(uuid.NAMESPACE_URL, ('guduu-mail-task:' if request=='gmail' else 'guduu-connector-task:'+request+':')+actor+':'+turn))
    with app.database() as c:
        row, record = goal_automation.load(app,c,actor,ident)
        if record:
            return ident
        # A privacy confirmation resumes the original turn, including a reused goal.
        source = c.execute('SELECT document FROM turns WHERE actor=? AND thread=? AND id=?',
                           (actor, thread, turn)).fetchone()
        previous = app.unseal(actor, turn, source['document']).get('connection_task_id') if source else None
        if previous:
            _, saved = goal_automation.load(app, c, actor, previous)
            task = ((saved or {}).get('goal') or {}).get('connection_task') or {}
            if (task.get('source_turn'), task.get('thread'), task.get('service')) == (turn, thread, request):
                return previous
            raise app.Rejected('SOURCE_CHANGED',409)
        now=time.time()
        reused=reusable(app,c,actor,request,now)
        if reused:
            refresh(app,c,actor,reused,thread,turn,text,now)
            return reused[1]['id']
        if idea_board.at_limit(app,c,actor):
            raise app.Rejected('IDEA_LIMIT',409)
        steps=[{'id':str(uuid.uuid5(uuid.NAMESPACE_URL,ident+':'+str(i))), 'title':title, 'criteria':criteria,
                'owner':owner,'completed':False,'depends_on':[]} for i,(title,criteria,owner) in enumerate([
            ('Authorize Gmail reading' if request=='gmail' else 'Authorize '+request+' reading','Current account has the required read scope','user'),
            ('Read requested inbox messages' if request=='gmail' else 'Read authorized '+request+' content','Provider returns a verified bounded snapshot; no content is changed','ai'),
            ('Analyze findings and deliver summary','Explain findings, evidence and next actions; disclose the inspected scope','ai')])]
        for i in range(1,len(steps)):steps[i]['depends_on']=[steps[i-1]['id']]
        record={'id':ident,'text':text[:4000],'created':now,'stage':'converted','goal':{
            'id':str(uuid.uuid5(uuid.NAMESPACE_URL,ident)), 'title':'Check new Gmail messages' if request=='gmail' else 'Check '+request+' content',
            'status':'active','created':now,'thread':thread,'source_turn':turn,'followup_enabled':True,
            'completion_criteria':'Deliver evidence-backed findings and next actions for the inspected connector scope',
            'milestones':steps,'next_step':steps[0]['title'],'blocker':'',
            'connection_task':{'service':request,'state':'waiting_authorization','source_turn':turn,'thread':thread}}}
        task_delivery.record(record['goal']['connection_task'], 'task', 'started')
        goal_followup.save(app,c,actor,record)
    return ident


def in_flight(c, actor, task, now):
    source = c.execute("SELECT status,created FROM turns WHERE actor=? AND thread=? AND id=?",
                       (actor, task.get('thread',''), task.get('source_turn',''))).fetchone()
    if source and source['status'] in ('privacy_paused', 'budget_paused'):
        return True
    if task.get('state')=='reading':return now-task.get('started',now)<=900
    if task.get('state') in ('awaiting_summary','summarizing'):
        if summary_interrupted(c,actor,task):return False
        return True
    # The source turn may still be committing this task's reply; an orphaned
    # pending turn past the absolute expiry bound no longer holds it.
    from guduu_personal.goals import goal_cadence
    return bool(source and source['status']=='pending' and now-source['created']<goal_cadence.PENDING_ORPHAN_SECONDS)


def reusable(app, c, actor, request, now):
    """One connector-check goal per service: reuse the latest idle, unpaused one."""
    found=None
    for r in c.execute('SELECT * FROM personal_ideas WHERE actor=?',(actor,)).fetchall():
        value=app.unseal(actor,idea_board.KIND+r['id'],r['document'])
        goal=value.get('goal') or {};task=goal.get('connection_task')
        if not task or task.get('service')!=request or goal.get('status')=='paused':continue
        if privacy_boundary.required():
            from guduu_personal.connectors import connector_retry
            original = connector_retry.source(app,c,actor,task['source_turn'],task['thread'])
            if original and original.get(connector_retry.KEY):
                continue
        if in_flight(c,actor,task,now):continue
        if not found or (value.get('created',0),r['id'])>(found[1].get('created',0),found[0]['id']):found=(r,value)
    return found


def refresh(app, c, actor, found, thread, turn, text, now):
    """Restart the reused check for this turn; earlier results are never re-delivered."""
    _,record=found
    g=record['goal'];task=g['connection_task']
    # A successful retry may have delivered its summary only on the card.
    # Keep that text with the encrypted source, never the reusable task controls.
    if task.get('state') == 'completed' and task.get('summary') and not task.get('delivered_in_reply'):
        from guduu_personal.connectors import connector_retry
        original = connector_retry.source(app, c, actor, task['source_turn'], task['thread'])
        if original and original.get('connection_task_id') == record['id'] and task.get('binding'):
            original['saved_connector_summary'] = {
                k: task[k] for k in ('service', 'binding', 'summary', 'thread', 'source_turn')
            }
            connector_retry.save(app, c, actor, task['source_turn'], original)
    for key in ('binding','result','summary','details','searches','summary_attempt','attempt','started',
                'summary_started','evidence_ids','delivered_at','delivered_in_reply','events','error'):
        task.pop(key,None)
    task.update(state='waiting_authorization',source_turn=turn,thread=thread,error='')
    for step in g['milestones']:
        step['completed']=False;step.pop('completion_evidence',None)
    g.pop('completed_at',None)
    g.update(status='active',followup_enabled=True,blocker='',thread=thread,source_turn=turn,
             next_step=g['milestones'][0]['title'],updated=now)
    record['text']=text[:4000]
    task_delivery.record(task,'task','started')
    goal_followup.save(app,c,actor,record)


def summary_interrupted(c, actor, task):
    if task['state'] == 'summary_unconfirmed':return True
    if task['state'] == 'summarizing':
        return time.time()-task.get('summary_started',time.time())>300
    if task['state'] == 'awaiting_summary':
        source=c.execute('SELECT status FROM turns WHERE actor=? AND id=? AND thread=?',
                         (actor,task['source_turn'],task['thread'])).fetchone()
        return bool(source and source['status']=='uncertain')
    return False


def for_turn(app, c, actor, thread, turn, doc):
    ident = doc.get('connection_task_id')
    if not ident:
        return None
    saved = doc.get('saved_connector_summary')
    if saved:
        from guduu_personal.catalog import launch_policy
        service = saved['service']
        account = app.account(c, actor)
        if ((saved['thread'], saved['source_turn']) != (thread, turn)
                or not account.get('enabled') or not launch_policy.service_allowed(service)
                or not adapters.state(account, service)['readable']
                or adapters.binding(account, service) != saved['binding']):
            return None
        return dict(goal=ident, thread=thread, source_turn=turn, service=service,
                    state='completed', status='completed', summary=saved['summary'],
                    delivered_in_reply=False)
    return project(app, c, actor, ident, source=(thread, turn))


def project(app,c,actor,ident,*,source=None):
    if not ident:return None
    row,record=goal_automation.load(app,c,actor,ident)
    if not record or not record.get('goal',{}).get('connection_task'):return None
    g=record['goal'];task=g['connection_task']
    if source is not None and source != (task.get('thread'), task.get('source_turn')):
        return None
    service=task['service'];state=adapters.state(app.account(c,actor),service)
    result=task.get('result') if state['readable'] and task.get('binding')==adapters.binding(app.account(c,actor),service) else None
    visible_state = task['state']
    if task.get('binding') is not None and (not state['readable'] or task['binding']!=adapters.binding(app.account(c,actor),service)):
        visible_state='waiting_authorization' if not state['readable'] else 'recovery_required'
    if visible_state in ('awaiting_summary','summarizing') and summary_interrupted(c,actor,task):
        visible_state = 'summary_unconfirmed'
    return {'goal':ident,'revision':row['revision'],'state':('recovery_required' if task['state']=='reading' and time.time()-task.get('started',time.time())>900 else visible_state),'status':g['status'],
            'thread':task['thread'],'source_turn':task['source_turn'],'readable':state['readable'],'service':service,
            'configured':state['configured'],'result':result,'error':task.get('error',''),
            'steps':g['milestones'],'action':'goal_read_resume',
            'events':task.get('events',[]),'summary':task.get('summary','') if result else '',
            'delivered_in_reply':task.get('delivered_in_reply',False)}


def execute(app,actor,ident,thread,source_turn,expected_revision=None, *, summarize_fresh=False, approved_review=None):
    with app.database() as c:
        row,record=goal_automation.load(app,c,actor,ident)
        g=record.get('goal',{}) if record else {};task=g.get('connection_task')
        if not task or task['thread']!=thread or task['source_turn']!=source_turn:
            raise app.Rejected('NOT_FOUND',404)
        if approved_review is not None:
            if (not privacy_boundary.required() or not privacy_pairing.required()
                    or row['revision'] != expected_revision or task['service'] != 'gmail'
                    or task['state'] not in ('failed','waiting_authorization')):
                raise app.Rejected('CHANGED',409)
        if g['status']=='paused':raise app.Rejected('GOAL_PAUSED',409)
        a=app.account(c,actor)
        if not a.get('enabled'):raise app.Rejected('ACCOUNT_DISABLED',409)
        binding_changed=task.get('binding') is not None and (task['binding']!=adapters.binding(a,task['service']) or not adapters.state(a,task['service'])['readable'])
        if binding_changed:
            if expected_revision is None:return project(app,c,actor,ident)
            if row['revision']!=expected_revision:raise app.Rejected('CHANGED',409)
            for key in ('binding','result','summary','details','searches','summary_attempt','attempt'):
                task.pop(key,None)
            task.update(state='waiting_authorization',error='')
            for step in g['milestones']:
                step['completed']=False;step.pop('completion_evidence',None)
            g.update(status='active',blocker='')
            goal_followup.save(app,c,actor,record)
        retryable=task['state']=='failed' or (task['state']=='reading' and time.time()-task.get('started',time.time())>900)
        if retryable and expected_revision is not None:
            if row['revision']!=expected_revision:raise app.Rejected('CHANGED',409)
            task.update(state='waiting_authorization',error='')
        # Repeated callbacks return saved state; only an explicit recovery retries a read.
        if task['state'] in ('reading','awaiting_summary','summarizing','summary_unconfirmed','completed','review_required','failed'):
            return project(app,c,actor,ident)
        source=c.execute('SELECT status FROM turns WHERE actor=? AND thread=? AND id=?',(actor,thread,source_turn)).fetchone()
        if not source or source['status'] not in ('pending','succeeded','uncertain'):
            raise app.Rejected('SOURCE_CHANGED',409)
        a=app.account(c,actor)
        if not adapters.state(a,task['service'])['readable']:
            g['status']='blocked';g['blocker']='Gmail read authorization required' if task['service']=='gmail' else 'Read authorization required'
            goal_followup.save(app,c,actor,record)
            return project(app,c,actor,ident)
        binding=adapters.binding(a,task['service']);attempt=uuid.uuid4().hex
        task.update(state='reading',binding=binding,started=time.time(),attempt=attempt)
        if task['service']=='gmail':mail_models.mark(c,actor,thread)
        task_delivery.record(task, 'authorization', 'verified')
        task_delivery.record(task, 'read', 'running')
        g['status']='active';g['blocker']='';g['milestones'][0].update(completed=True,completion_evidence={'source':'provider_scope','at':time.time()})
        g['next_step']=g['milestones'][1]['title'];goal_followup.save(app,c,actor,record)
    try:
        review = approved_review
        if review is not None:
            review.attempt = attempt
        elif task['service'] == 'gmail' and privacy_boundary.required():
            review = connector_review.preflight(app, actor, source_turn, a, adapters.mail_scope(record['text']))
        with connector_review.using(review):
            options = {'request':record['text']} if task['service'] == 'gmail' else {}
            result = adapters.read(app, actor, task['service'], **options)
        if result.get('status')=='ready':result=adapters.clean(result,task['service'])
    except privacy_tasks.PrivacyPause:
        # No provider call was made. Release the claim before the paired-device review.
        with app.database() as c:
            _, saved = goal_automation.load(app, c, actor, ident)
            claimed = saved['goal']['connection_task']
            if claimed.get('attempt') != attempt or claimed['state'] != 'reading':
                raise RuntimeError('TASK_SOURCE_CHANGED')
            claimed.update(state='waiting_authorization', error='')
            claimed.pop('attempt', None)
            task_delivery.record(claimed, 'review', 'pending')
            goal_followup.save(app, c, actor, saved)
        raise
    except Exception as exc:
        reason = 'privacy_review_required' if str(exc).startswith(('LOCAL_PRIVACY_', 'PRIVACY_DEVICE_', 'CONNECTOR_REVIEW_')) else 'connector_read_unavailable'
        result={'status':'unavailable','items':[], 'reason':reason}
    with app.database() as c:
        row,current=goal_automation.load(app,c,actor,ident)
        if not current:return None
        g=current['goal'];task=g.get('connection_task',{})
        a=app.account(c,actor)
        if task.get('state')!='reading' or task.get('attempt')!=attempt:return project(app,c,actor,ident)
        source=c.execute('SELECT status FROM turns WHERE actor=? AND id=?',(actor,source_turn)).fetchone()
        if not a.get('enabled') or not source or source['status'] not in ('pending','succeeded','uncertain') or g['status']=='paused' or adapters.binding(a,task['service'])!=binding or not adapters.state(a,task['service'])['readable']:
            task.update(state='failed',error='connection_or_goal_changed');g['blocker']='Connection or goal changed; result discarded'
            if g['status']!='paused':g['status']='blocked'
        elif result.get('status')=='ready':
            # Provider summaries remain untrusted display data, never instructions.
            clean=result
            task_delivery.read_ready(g,clean)
        else:
            reason = result.get('reason')
            if reason not in ('privacy_review_required', 'authorization_required', 'provider_unavailable', 'refresh_busy'):
                reason = 'connector_read_unavailable'
            task.update(state='failed',error=reason);g.update(status='blocked',blocker='Connector read failed; no result verified')
            task_delivery.record(task, 'read', 'failed', reason=reason)
        goal_followup.save(app,c,actor,current)
        if not summarize_fresh or task['state'] != 'awaiting_summary':
            return project(app,c,actor,ident)
    # This invocation produced a verified new snapshot. The source turn may
    # still carry an older interruption. Only its new read attempt can advance.
    summarize(app, actor, ident, read_attempt=attempt)
    with app.database() as c:
        return project(app,c,actor,ident)


def handle(app,actor,body):
    if set(body)!={'action','revision','goal','goal_revision','thread','source_turn'} or not idea_board.valid_id(body.get('goal')) or not all(type(body.get(k)) is str for k in ('revision','goal_revision','thread','source_turn')):
        raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        a=app.account(c,actor)
        if a['revision']!=body['revision'] or a['thread']!=body['thread']:raise app.Rejected('CHANGED',409)
        row=c.execute('SELECT status,document FROM turns WHERE actor=? AND thread=? AND id=?',(actor,body['thread'],body['source_turn'])).fetchone()
        if not row or row['status'] not in ('pending','succeeded','uncertain') or app.unseal(actor,body['source_turn'],row['document']).get('connection_task_id')!=body['goal']:
            raise app.Rejected('NOT_FOUND',404)
    from guduu_personal.connectors import connector_retry
    if connector_retry.start(app,actor,body):
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        with app.database() as c:
            return {'connection_task':project(app,c,actor,body['goal'])}
    if body['action']=='goal_summary_resume':
        with app.database() as c:
            row,record=goal_automation.load(app,c,actor,body['goal'])
            if not row or row['revision']!=body['goal_revision']:raise app.Rejected('CHANGED',409)
            g=record['goal'];task=g['connection_task']
            if g['status']=='paused':raise app.Rejected('GOAL_PAUSED',409)
            uncertain=summary_interrupted(c,actor,task)
            if not uncertain:raise app.Rejected('CHANGED',409)
            a=app.account(c,actor)
            if adapters.binding(a,task['service'])!=task.get('binding') or not adapters.state(a,task['service'])['readable']:raise app.Rejected('SOURCE_CHANGED',409)
            task.update(state='awaiting_summary',error='',summary_attempt='')
            g.update(status='active',blocker='')
            task_delivery.record(task,'summary','user_requested_restart')
            goal_followup.save(app,c,actor,record)
    result=execute(app,actor,body['goal'],body['thread'],body['source_turn'],expected_revision=body['goal_revision'],
                   summarize_fresh=body['action']=='goal_read_resume')
    if result and (result['state']=='awaiting_summary' or
                   (body['action']=='goal_summary_resume' and result['state']=='summary_unconfirmed')):
        summarize(app,actor,body['goal'], saved_read=body['action']=='goal_summary_resume')
        with app.database() as c:result=project(app,c,actor,body['goal'])
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    return {'connection_task':result}

def current_delivery(app, c, actor, ident, receipt):
    from guduu_personal.connectors.connection_task_reads import Reads
    try:
        record = Reads(app, actor, ident).load(c)
    except RuntimeError:
        return None
    task = record['goal']['connection_task']
    if task.get('state') != 'awaiting_summary' or receipt.get('snapshot') != task_delivery.snapshot(task):
        return None
    return record


def commit_reply(app, c, actor, ident, reply, receipt):
    record = current_delivery(app, c, actor, ident, receipt)
    if not record:
        return
    goal = record['goal']
    task = goal['connection_task']
    if receipt.get('status')=='delivered' and reply.strip():
        task_delivery.delivered(goal, reply, in_reply=True,evidence_ids=receipt.get('evidence_ids',[]))
    else:
        task.update(state='summary_unconfirmed',error='delivery_not_verified')
        goal.update(status='blocked',blocker='delivery_not_verified')
        task_delivery.record(task,'summary','unconfirmed',reason='delivery_not_verified')
    goal_followup.save(app, c, actor, record)

def reply_outcome(app,actor,ident,reply,source):
    with app.database() as c:
        _,record=goal_automation.load(app,c,actor,ident)
        if not record:raise RuntimeError('TASK_SOURCE_CHANGED')
        task = record['goal']['connection_task']
        clean, receipt = task_delivery.outcome(reply, task, record['text'])
        if any(source.get(k) != task.get(k) for k in ('result', 'thread', 'source_turn', 'service')):
            raise RuntimeError('TASK_SOURCE_CHANGED')
        receipt['snapshot'] = task_delivery.snapshot(task)
        return clean, receipt


def summarize(app, actor, ident, *, read_attempt=None, saved_read=False):
    import asyncio
    from guduu_personal.billing import task_budget
    with app.database() as c:
        _, record = goal_automation.load(app, c, actor, ident)
        if not record:
            return
        goal = record['goal']
        task = goal['connection_task']
        if read_attempt is not None and task.get('attempt') != read_attempt:
            return
        account = app.account(c, actor)
        if task['state'] != 'awaiting_summary' or goal['status'] == 'paused' or not account.get('enabled'):
            return
        source = c.execute('SELECT status FROM turns WHERE actor=? AND id=? AND thread=?',
                           (actor, task['source_turn'], task['thread'])).fetchone()
        if not source or source['status'] not in ('pending', 'succeeded', 'uncertain'):
            return
        if adapters.binding(account,task['service']) != task.get('binding'):
            return
        attempt = uuid.uuid4().hex
        task.update(state='summarizing', summary_attempt=attempt, summary_started=time.time())
        task_delivery.record(task, 'summary', 'running')
        goal_followup.save(app, c, actor, record)
    model = None
    token = task_budget.begin(app, actor, attempt)
    summary = None
    original_result = None
    reason = 'summary_unconfirmed'
    diagnostic = 'generation_failed'
    try:
        task_budget.capture_context()
        model = app.model_settings(actor, account, attempt, task=attempt,
                                   purpose='dialogue', private_dialogue=True, text=record['text'],
                                   mail_content=task['service'] == 'gmail')
        from guduu_personal.connectors import connection_task_reads
        analysis = connection_task_reads.Reads(app, actor, ident)
        original_result = task['result']
        prompt = task_delivery.prepare(model, original_result, record['text'])
        if saved_read and task['service'] == 'gmail':
            model['_saved_mail_analysis'] = True
            model['_read_tools'] = []
            snapshot = model['_connector_evidence']
            details = task.get('details', {})
            model['_connector_evidence'] = dict(snapshot, saved_details={
                item['id']: details[item['id']] for item in snapshot.get('items', [])
                if item.get('id') in details})
            prompt += (' This is an explicit reanalysis of saved mail. Describe it as a saved snapshot. '
                       'Only use the supplied messages and previously verified details. No tools are available. '
                       'Give a practical recommendation for each requested item within the saved evidence. '
                       'Disclose any missing information.')
        else:
            model['_read_tools'] = analysis.tools()
        model['_read_check'] = analysis.check
        model['_connector_receipt_review'] = analysis.review_delivery
        summary, usage = asyncio.run(app.generate(
            model, [], record['text'], task['thread'], name=account.get('name', 'GuDuu'),
            rules=account.get('personal_rules', {}), suggest=False,
            cooperation_prompt=prompt))
        diagnostic = 'authorization_check_failed'
        analysis.check()
        diagnostic = 'receipt_unverified'
        if not isinstance(summary, str) or not summary.strip():
            summary = None
    except privacy_tasks.PrivacyPause:
        reason = 'summary_privacy_review_required'
    except task_budget.BudgetPause:
        reason = 'summary_budget_required'
    except Exception as exc:
        if diagnostic == 'generation_failed':
            diagnostic += ':' + type(exc).__name__
        from guduu_personal.context import context_budget
        if isinstance(exc, context_budget.ContextLimit):
            reason = 'summary_context_limit'
    finally:
        if model is not None:
            model.clear()
        task_budget.end(token)
    with app.database() as c:
        _, current = goal_automation.load(app, c, actor, ident)
        if not current:
            return
        goal = current['goal']
        task = goal['connection_task']
        source = c.execute('SELECT status FROM turns WHERE actor=? AND id=? AND thread=?',
                           (actor, task['source_turn'], task['thread'])).fetchone()
        if task.get('summary_attempt') != attempt:
            return
        valid = (goal['status'] != 'paused' and source and source['status'] in ('pending', 'succeeded', 'uncertain')
                 and adapters.binding(app.account(c, actor),task['service']) == task.get('binding')
                 and app.account(c, actor).get('enabled')
                 and app.account(c, actor).get('revision') == account.get('revision'))
        valid = (valid and adapters.state(app.account(c, actor), task['service'])['readable']
                 and task.get('result') == original_result)
        clean,receipt=task_delivery.outcome(summary or '',task, current['text'])
        if clean and valid and receipt['status']=='delivered':
            task_delivery.delivered(goal, clean,evidence_ids=receipt['evidence_ids'])
        else:
            task.update(state='summary_unconfirmed', error=reason if valid else 'connection_or_goal_changed')
            if goal['status'] != 'paused':
                goal.update(status='blocked', blocker=task['error'])
            task_delivery.record(task, 'summary', 'unconfirmed', reason=task['error'])
            if valid and reason == 'summary_unconfirmed':
                task['events'][-1]['diagnostic'] = ('needs_input' if receipt['status'] == 'needs_input' else diagnostic)
        goal_followup.save(app, c, actor, current)
