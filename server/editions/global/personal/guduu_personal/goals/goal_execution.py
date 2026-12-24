# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable, read-only reconciliation of explicitly goal-bound file generation.

No dispatch or replay: execution remains in the existing authorized chat request.
File integrity is evidence of an artifact, never proof of semantic goal completion.
"""
import hashlib
import json
import time
from guduu_personal.goals import idea_board
from guduu_personal.files import generated_files
from guduu_personal.goals import goal_followup


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_goal_execution(actor TEXT,turn TEXT,goal TEXT,step TEXT,state TEXT,document TEXT,PRIMARY KEY(actor,turn))')


def valid(value):
    return value is None or (type(value) is dict and set(value)=={'goal','revision','step','evidence'} and all(type(value[k]) is str for k in value) and idea_board.valid_id(value['goal']) and idea_board.valid_id(value['step']) and len(value['revision'])<=36 and 0<len(value['evidence'])<=1000)


def contract(step):
    return hashlib.sha256(json.dumps({k:step.get(k) for k in ('id','title','criteria','owner','depends_on')},sort_keys=True).encode()).hexdigest()


def load_goal(app,c,actor,ident):
    row=c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
    return (row,app.unseal(actor,idea_board.KIND+ident,row['document'])) if row else (None,None)


def bind(app,c,actor,thread,turn,text,value,output_format):
    if not value or not valid(value) or value['evidence'] not in text:return False
    if output_format not in ('txt','md','csv','json','docx','xlsx','pptx','pdf'):return False
    prior=c.execute('SELECT * FROM personal_goal_execution WHERE actor=? AND turn=?',(actor,turn)).fetchone()
    if prior:return prior['goal']==value['goal'] and prior['step']==value['step']
    row,record=load_goal(app,c,actor,value['goal'])
    if not row or row['revision']!=value['revision'] or not record.get('goal'):return False
    goal=record['goal'];steps=goal.get('milestones',[])
    step=next((s for s in steps if s['id']==value['step']),None)
    if goal['status']!='active' or not step or step.get('operation') or step['completed']:return False
    done={s['id'] for s in steps if s['completed']}
    if not set(step.get('depends_on',[]))<=done:return False
    source=c.execute('SELECT status FROM turns WHERE actor=? AND thread=? AND id=?',(actor,thread,turn)).fetchone()
    if not source or source['status']!='pending':return False
    document=dict(thread=thread,format=output_format,contract=contract(step),evidence=value['evidence'],created=time.time())
    c.execute('INSERT INTO personal_goal_execution VALUES(?,?,?,?,?,?)',(actor,turn,value['goal'],value['step'],'waiting_result',app.seal(actor,'goal-execution:'+turn,document)))
    return True


def reviewed_files(app, c, actor, goal_id, step):
    evidence = step['completion_evidence']
    turn, thread = evidence['turn'], evidence['thread']
    event = c.execute("SELECT document FROM personal_goal_execution WHERE actor=? AND turn=? AND goal=? AND step=? AND state='accepted'",
                      (actor, turn, goal_id, step['id'])).fetchone()
    source = c.execute("SELECT document FROM turns WHERE actor=? AND thread=? AND id=? AND status='succeeded'",
                       (actor, thread, turn)).fetchone()
    if not event or not source or c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',
                                            (actor, thread)).fetchone():
        raise ValueError('INPUT_RESULT_UNAVAILABLE')
    data = app.unseal(actor, 'goal-execution:'+turn, event['document'])
    try:
        item = app.unseal(actor, turn, source['document'])['generated_file']
        generated_files.verified_bytes(item)
        files = [{k:item[k] for k in ('name','format','size','digest')}]
        if (data['thread'] != thread or data['contract'] != contract(step)
                or data['files'] != files or evidence['files'] != files):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError('INPUT_RESULT_CHANGED') from None
    return files


def reconcile(app,c,actor,turn):
    event=c.execute('SELECT * FROM personal_goal_execution WHERE actor=? AND turn=?',(actor,turn)).fetchone()
    if not event or event['state'] not in ('waiting_result','paused','awaiting_review','needs_input'):return False
    data=app.unseal(actor,'goal-execution:'+turn,event['document'])
    if data.get('files') and not data.get('verified_files'):data['verified_files']=data['files']
    row,record=load_goal(app,c,actor,event['goal'])
    goal=record.get('goal') if record else None
    step=next((s for s in goal.get('milestones',[]) if s['id']==event['step']),None) if goal else None
    source=c.execute('SELECT status,document FROM turns WHERE actor=? AND thread=? AND id=?',(actor,data['thread'],turn)).fetchone()
    deleted=c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',(actor,data['thread'])).fetchone()
    state='waiting_result';reason='pending';files=[]
    if not goal or not step:state,reason='unavailable','goal_removed'
    elif deleted or not source:state,reason='unavailable','source_removed'
    elif step['completed'] or goal['status']=='completed':state,reason='superseded','already_completed'
    elif step.get('operation') or contract(step)!=data['contract']:state,reason='needs_input','plan_changed'
    elif goal['status']=='paused':state,reason='paused','goal_paused'
    elif source['status']=='pending':return False
    elif source['status']!='succeeded':state,reason='needs_input','execution_'+source['status']
    else:
        done={s['id'] for s in goal.get('milestones',[]) if s['completed']}
        if not set(step.get('depends_on',[]))<=done:state,reason='needs_input','prerequisite_changed'
        else:
            doc=app.unseal(actor,turn,source['document']);item=doc.get('generated_file')
            try:
                generated_files.verified_bytes(item)
                if item.get('format')!=data['format'] or type(item.get('name')) is not str or not 0<len(item['name'])<=200:raise ValueError('FILE_FORMAT')
                files=[{k:item[k] for k in ('name','format','size','digest')}]
                state,reason='awaiting_review','artifact_integrity_verified'
                verified=data.get('verified_files') or data.get('files')
                if verified and verified!=files:state,reason='needs_input','artifact_changed'
                else:data['verified_files']=files
            except (ValueError,TypeError,KeyError):state,reason='needs_input','artifact_unverified'
    if state==event['state'] and reason==data.get('reason') and files==data.get('files',[]):return False
    data.setdefault('transitions',[]).append(dict(before=event['state'],after=state,reason=reason,at=time.time()))
    data.update(state=state,reason=reason,files=files,checked=time.time())
    c.execute('UPDATE personal_goal_execution SET state=?,document=? WHERE actor=? AND turn=?',(state,app.seal(actor,'goal-execution:'+turn,data),actor,turn))
    if goal and step and state in ('awaiting_review','needs_input','unavailable') and goal['status']=='active':
        # Append immutable source references, not model prose or file contents.
        evidence=step.setdefault('execution_evidence',[])
        updated=dict(turn=turn,thread=data['thread'],state=state,reason=reason,files=files,checked=data['checked'])
        evidence[:]=[e for e in evidence if e.get('turn')!=turn]+[updated]
        step['execution_evidence']=evidence[-20:]
        goal['execution']=dict(step=step['id'],turn=turn,thread=data['thread'],state='waiting_input',reason=reason)
        goal_followup.save(app,c,actor,record)
    return True


def tick(app):
    count=0
    with app.database() as c:
        rows=c.execute("SELECT actor,turn FROM personal_goal_execution WHERE state IN ('waiting_result','paused','awaiting_review','needs_input')").fetchall()
        for row in rows:count+=reconcile(app,c,row['actor'],row['turn'])
    return count


def inbox(app,c,actor):
    results=[]
    for pending in c.execute("SELECT turn FROM personal_goal_execution WHERE actor=? AND state IN ('awaiting_review','needs_input')",(actor,)).fetchall():reconcile(app,c,actor,pending['turn'])
    for row in c.execute("SELECT * FROM personal_goal_execution WHERE actor=? AND state IN ('awaiting_review','needs_input')",(actor,)):
        data=app.unseal(actor,'goal-execution:'+row['turn'],row['document'])
        goal_row,record=load_goal(app,c,actor,row['goal']);goal=record.get('goal') if record else None
        step=next((s for s in goal.get('milestones',[]) if s['id']==row['step']),None) if goal else None
        if not goal or not step or step['completed'] or goal['status']!='active' or contract(step)!=data['contract']:continue
        if c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',(actor,data['thread'])).fetchone():continue
        results.append(dict(revision=goal_row['revision'],goal=row['goal'],step=row['step'],title=goal['title'],step_title=step['title'],criteria=step.get('criteria',''),turn=row['turn'],thread=data['thread'],state=row['state'],reason=data['reason'],files=data['files']))
    return results[-100:]



def review(app,actor,body):
    if set(body)!={'action','turn','revision'} or any(type(body[k]) is not str for k in ('turn','revision')) or len(body['turn'])>64:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        event=c.execute('SELECT * FROM personal_goal_execution WHERE actor=? AND turn=?',(actor,body['turn'])).fetchone()
        if not event:raise app.Rejected('GOAL_RESULT_UNAVAILABLE',404)
        row,record=load_goal(app,c,actor,event['goal'])
        goal=record.get('goal') if record else None
        step=next((s for s in goal.get('milestones',[]) if s['id']==event['step']),None) if goal else None
        if not row or not step:raise app.Rejected('GOAL_RESULT_UNAVAILABLE',404)
        if event['state']=='accepted' and step['completed']:
            if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
            return {'idea':{**record,'revision':row['revision']}}
        if row['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
        reconcile(app,c,actor,body['turn'])
        event=c.execute('SELECT * FROM personal_goal_execution WHERE actor=? AND turn=?',(actor,body['turn'])).fetchone()
        if event['state']!='awaiting_review' or goal['status']!='active':raise app.Rejected('GOAL_RESULT_UNAVAILABLE',409)
        data=app.unseal(actor,'goal-execution:'+body['turn'],event['document'])
        done={s['id'] for s in goal.get('milestones',[]) if s['completed']}
        if not set(step.get('depends_on',[]))<=done:raise app.Rejected('GOAL_DEPENDENCY_INCOMPLETE',409)
        step.update(completed=True,completion_evidence=dict(source='user_result_review',turn=body['turn'],thread=data['thread'],files=data['files'],at=time.time()))
        pending,ready=goal_followup.remaining(goal)
        goal['execution']=dict(state='continue' if pending else 'waiting_input',reason='next_step_ready' if ready else 'confirm_goal_outcome',turn=body['turn'])
        goal['next_step']=ready[0]['title'] if ready else ''
        goal['updated']=time.time()
        goal_followup.save(app,c,actor,record)
        data.setdefault('transitions',[]).append(dict(before=event['state'],after='accepted',reason='user_result_review',at=time.time()))
        c.execute('UPDATE personal_goal_execution SET state=?,document=? WHERE actor=? AND turn=?',('accepted',app.seal(actor,'goal-execution:'+body['turn'],data),actor,body['turn']))
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        row=c.execute('SELECT revision FROM personal_ideas WHERE actor=? AND id=?',(actor,event['goal'])).fetchone()
        return {'idea':{**record,'revision':row['revision']}}
