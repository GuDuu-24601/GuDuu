# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable personal agent: explicit grant, one leased action, review, checkpoint.

No read-time execution. A separate worker owns advancement. The encrypted grant
is bound to the human, room audience, source event, approved goal and rule version.
"""
import http.client
import hashlib
import json
import re
import uuid
from sqlalchemy import insert,select,update,or_
from .channel_ai_agent_schema import jobs,health
from . import task_waiting
from .channel_ai_schema import turns
from .channel_ai_contract import digest
from .personal_model_json import decode as _decode
from .service import OrgError
from . import task_usage_observation as usage_observation
from .channel_ai_agent_tools import calculate,read_url,ToolError
from . import channel_ai_tool_registry as tool_registry
from . import task_state_events
from . import channel_ai_quality as quality
from . import channel_ai_artifact_inputs as artifact_inputs

ACTIVE={'ready','running'}
PAUSED={'paused','budget','waiting','uncertain'}
WINDOW_SECONDS=1800
# Must exceed the 240-second model RPC; status and worker recovery share it.
MODEL_LEASE_SECONDS=300
WINDOW_TOKENS=100000
PROMPT_CHARS=32000
PROMPT_BYTES=32000

def compact(value):return json.dumps(value,ensure_ascii=False,separators=(',',':'))

def credential_scope(data):
    return digest([data.get(k) for k in ('event','sequence','deadline','context_digest','control_revision')])

def document_context(data):
    """Keep live document identities independent of the number of tool receipts."""
    documents=tool_registry.documents(data)
    parents={a.get('parent') for a in documents if a.get('parent')}
    return [dict(id=a['id'],title=a['title'],sha256=a.get('sha256'),parent=a.get('parent'),
                 summary=a['content'][:200]) for a in documents if a['id'] not in parents][-32:]

def receipt_context(step):
    """Keep complete document pages and their continuation cursor together."""
    if not step:return None
    last=dict(step)
    artifact=last.get('artifact')
    if not artifact:return last
    full_page=last.get('tool')=='inspect'
    if last.get('tool')=='tool':
        try:
            call=tool_registry.decode_call(last.get('argument',''))
            full_page=call['name'] in ('guduu.artifacts.read','guduu.artifacts.list')
        except (ValueError,TypeError,KeyError,ToolError):
            pass
    content=artifact['content']
    if full_page:
        try:
            page=json.loads(content)
            full_page=type(page)is dict and 'next_offset' in page
        except (ValueError,TypeError):
            full_page=False
    last['artifact']=dict(artifact,content=content if full_page else content[:2000],
                          truncated=False if full_page else len(content)>2000)
    return last

def pending_document_reads(data, require_multiple=True):
    """Require actual, gap-free readback of current multi-document outputs.

    Write receipts and old parent versions are not evidence of reading the saved
    result. Read text is compared with immutable content, not model assertions.
    """
    documents=tool_registry.documents(data)
    parents={a.get('parent') for a in documents if a.get('parent')}
    latest={a['id']:a for a in documents if a['id'] not in parents}
    if require_multiple and len(latest)<2:return []
    ranges={identity:[] for identity in latest}
    for step in data['steps']:
        if step.get('status')!='completed' or not step.get('artifact'):continue
        try:
            if step.get('tool')=='tool':
                call=tool_registry.decode_call(step.get('argument',''))
                if call['name']!='guduu.artifacts.read':continue
            elif step.get('tool')!='inspect':continue
            page=json.loads(step['artifact']['content'])
            if type(page)is not dict:continue
            identity=page.get('id',page.get('artifact'));source=latest.get(identity)
            if source is None:continue
            offset=page['offset'];text=page['text']
            if type(offset)is not int or offset<0 or type(text)is not str or not text:continue
            end=offset+len(text)
            if end>len(source['content']) or source['content'][offset:end]!=text:continue
            if step['tool']=='tool' and page.get('sha256')!=hashlib.sha256(source['content'].encode()).hexdigest():continue
            if page.get('next_offset')!=(end if end<len(source['content']) else None):continue
            ranges[identity].append((offset,end))
        except (ValueError,TypeError,KeyError,ToolError):continue
    pending=[]
    for identity,source in latest.items():
        through=0
        for start,end in sorted(ranges[identity]):
            if start>through:break
            through=max(through,end)
        if through<len(source['content']):pending.append(dict(id=identity,offset=through))
    return pending


def readback_documents_context(data):
    """Carry every verified current body and explicitly authorized source together."""
    unread={item['id'] for item in pending_document_reads(data,require_multiple=False)}
    return [{key:doc.get(key) for key in ('id','title','sha256','parent','content','source_task')}
            for doc in quality.context_documents(data) if doc['id'] not in unread]


def review_document_context(data):
    """Compare complete outputs with their fully read, read-only source documents."""
    docs=quality.context_documents(data)
    unread={item['id'] for item in pending_document_reads(data,require_multiple=False)}
    if not quality.outputs(data) or any(doc['id'] in unread for doc in docs):return None
    return readback_documents_context(data)


def repeated_document_reads(data):
    """Stop after three unchanged repeat pages with no intervening useful action.

    New pages are progress. Writes and other actions reset the run. This uses
    actual successful receipts, never the model's progress claims.
    """
    seen=set();repeats=0
    for step in data['steps']:
        try:
            if step.get('status')!='completed':raise ValueError()
            if step.get('tool')=='tool':
                if tool_registry.decode_call(step.get('argument',''))['name']!='guduu.artifacts.read':raise ValueError()
            elif step.get('tool')!='inspect':raise ValueError()
            page=json.loads(step['artifact']['content'])
            key=(page.get('id',page.get('artifact')),page['offset'],page['text'],page.get('sha256'))
            if not key[0] or not key[2]:raise ValueError()
            repeats=repeats+1 if key in seen else 0
            seen.add(key)
        except (ValueError,TypeError,KeyError,ToolError):
            seen.clear();repeats=0
    return repeats>=3


def pending_child_parent(data):
    parent = quality.required_child_parent(data)
    if parent and not any(doc.get('parent') == parent['id'] for doc in tool_registry.documents(data)):
        return parent
    return None


def completion_issue(data, decision):
    """Minimum evidence gates; these do not substitute for owner acceptance."""
    if pending_child_parent(data):return 'A required child version has not been saved under its original parent.'
    if decision['remaining']:return '任務還有未完成步驟，不能標記交付；請繼續處理或說明阻塞原因。'
    if data.get('quality') and (data['quality']['stage']!='passed' or data['quality'].get('approved_signature')!=quality.signature(data)):return '交付檢查尚未通過，已有成果保留。'
    if data['phase']!='review' or not tool_registry.documents(data):return '尚無經過複核的保存成果，不能標記交付。'
    if not data['steps'] or data['steps'][-1].get('status')!='completed':return '最後一步沒有成功，已保留成果；請核對並處理失敗步驟。'
    if pending_document_reads(data,require_multiple=not bool(data.get('quality'))):return '最新成果尚未完整讀回複核，不能宣稱一致或完成；請按待核對文檔及頁碼讀取，再逐項比較驗收要求。'
    return None

def rejected_decision(data, receipt, now, diagnostic=None):
    """Known complete inference, rejected BEFORE tools. Never replay a command."""
    if receipt.get('state')!='succeeded':raise ValueError('unknown_model_result')
    data['decision_errors']=data.get('decision_errors',0)+1
    data['steps'].append(dict(title='檢查執行指令格式',status='failed',tool='decision',argument='',
        started_at=now*1000,finished_at=now*1000,artifact=None,
        error=diagnostic or 'invalid_decision_format: No tool ran. Return complete JSON; argument may be a tool object. Keep terminal commands <=6000 characters and tool arguments <=12000; split larger writes into append commands.'))
    data.update(phase='review',pending=None,billing=receipt['billing'])
    if receipt['usage']:
        used=receipt['usage']['total_tokens'];data['window_tokens']+=used;data['total_tokens']+=used
    if receipt['billing']!='reported':
        data['reason']='本次用量回執尚未確認，已暫停後續調用。';return 'budget'
    if data['decision_errors']>=2:
        data['reason']='執行指令連續未通過格式檢查，尚未執行該操作；已有進度保留。';return 'waiting'
    data['reason']='執行指令未通過格式檢查，正在調整；尚未執行該操作。'
    return 'ready'

class PersonalTaskAgent:
    def __init__(self,service):self.service=service;self.c=service.conversation
    def where(self,room,identity=None):
        return (*self.c.where(jobs,room,room), *((jobs.c.id==identity,) if identity else ()))
    def row(self,conn,room,identity=None):
        return conn.execute(select(jobs).where(*self.where(room,identity)).order_by(jobs.c.updated_at.desc(),jobs.c.id.desc())).mappings().first()
    def save(self,conn,row,data,state):
        # A status request can refresh the same grant's bearer while a model
        # call is in flight. Do not let the worker's older snapshot erase it.
        live=self.row(conn,row['room_id'],row['id'])
        renewed=self.c.open(live).get('renewed_credential') if live else None
        if state in ACTIVE and renewed and renewed.get('scope')==credential_scope(data):
            data['renewed_credential']=renewed
        elif state not in ACTIVE:
            data.pop('renewed_credential',None)
            data.pop('auth_wait',None)
        revision=uuid.uuid4().hex
        now=int(self.c.clock())
        task_waiting.checkpoint(data,self.c.open(live) if live else None,state,now)
        task_state_events.append(data,self.c.open(live) if live else None,state,row['id'],revision,now)
        conn.execute(update(jobs).where(*self.where(row['room_id'],row['id'])).values(state=state,
            version=revision,updated_at=now,document=self.c.seal(row,data)))
    def worker_guard(self,conn,row,data,*,yield_to_chat=True):
        if self.c.clock()>=data['deadline']:raise OrgError('TASK_GRANT_EXPIRED',409)
        live=self.row(conn,row['room_id'],row['id'])
        renewed=self.c.open(live).get('renewed_credential') if live and live['state'] in ACTIVE else None
        token=data['token']
        if (renewed and renewed.get('scope')==credential_scope(data) and
                self.c.clock()<data['deadline'] and isinstance(renewed.get('token'),str)):
            token=renewed['token']
        try:snap=self.guard(conn,row,data,token)
        except OrgError as exc:
            # Authentication may rotate while the (read-only) guard is checking
            # upstream state. Only use a newly supplied same-grant credential;
            # never retry a revoked bearer or relax any authority check.
            if exc.code!='LOGIN_REQUIRED':raise
            latest=self.row(conn,row['room_id'],row['id'])
            fresh=self.c.open(latest).get('renewed_credential') if latest and latest['state'] in ACTIVE else None
            if not (fresh and fresh.get('scope')==credential_scope(data) and
                    self.c.clock()<data['deadline'] and isinstance(fresh.get('token'),str) and fresh['token']!=token):raise
            token=fresh['token'];snap=self.guard(conn,row,data,token)
        data['token']=token
        control=self.service.execution.control(token,row['room_id'],row['room_id']) if yield_to_chat else {}
        if control.get('foreground_busy') is True:
            raise OrgError('FOREGROUND_CHAT_ACTIVE',409)
        return snap
    def authentication_recoverable(self,row,data):
        return (row['state']=='paused' and data.get('wait_cause')=='authentication'
                and data.get('failure_code')=='LOGIN_REQUIRED'
                and self.c.clock()<data['deadline'] and data.get('pending')
                and data.get('billing') in {'reported','not_sent'})

    def renew_credential(self,token,room,identity):
        """Renew the same grant; only an authentication-only wait may resume."""
        c=self.c
        with c.engine.begin() as conn:
            c.lock(conn,room,room);row=self.row(conn,room,identity)
            if not row:return
            data=c.open(row)
            recovering=self.authentication_recoverable(row,data)
            if row['state'] not in ACTIVE and not recovering:return
            if c.clock()>=data['deadline']:return
            existing=data.get('renewed_credential') or {}
            if token==existing.get('token',data['token']):return
            self.guard(conn,row,data,token)
            data['renewed_credential']={'scope':credential_scope(data),'token':token}
            if recovering:
                data['token']=token
                data.pop('wait_cause',None);data.pop('auth_wait',None)
                data['reason']=''
                self.save(conn,row,data,'ready')
                return
            conn.execute(update(jobs).where(*self.where(room,identity),jobs.c.version==row['version'],
                jobs.c.document==row['document']).values(document=c.seal(row,data)))
    def await_fresh_credential(self,conn,row,data,*,cached_result=True):
        # Wait only before dispatch or with a fully received, unapplied result.
        # A fresh same-grant bearer must still pass every authority check.
        if (self.c.clock()>=data['deadline'] or data.get('billing')=='unknown' or
                cached_result and (not data.get('pending') or data.get('billing')!='reported')):return False
        fresh=self.c.open(row).get('renewed_credential') or {}
        failed_token=fresh['token'] if fresh.get('scope')==credential_scope(data) and isinstance(fresh.get('token'),str) else data['token']
        data['auth_wait']={'scope':credential_scope(data),
            'until':min(self.c.clock()+45,data['deadline']),
            'token_hash':hashlib.sha256(failed_token.encode()).hexdigest()}
        data['reason']=('The model result is saved. ' if cached_result else '')+'Waiting for this account to renew its sign-in; this step has not executed.'
        self.save(conn,row,data,'ready');return True

    def record_usage(self, room, identity, request_id, receipt, lease, data):
        # Usage can arrive after Stop. Save only numeric evidence into the live
        # row; never restore its former state, authorization or pending action.
        c=self.c
        with c.engine.begin() as conn:
            c.lock(conn,room,room);live=self.row(conn,room,identity)
            if live is None:return False
            active=live['version']==lease and live['state']=='running'
            if receipt is None and not active:return False
            saved=c.open(live)
            usage_observation.record(saved,'execution:'+request_id,receipt,phase='execution')
            conn.execute(update(jobs).where(*self.where(room,identity)).values(document=c.seal(live,saved)))
            if active:
                for key in ('usage_records','usage_historical_gap','usage_legacy_total'):
                    if key in saved:data[key]=saved[key]
            return active

    def ready(self):
        with self.c.engine.connect() as conn:
            stamp=conn.execute(select(health.c.updated_at).where(health.c.namespace==self.c.tasks.service.namespace,
                health.c.server_name==self.c.tasks.verifier.server_name)).scalar()
        return stamp is not None and 0<=self.c.clock()-stamp<120
    def guard(self,conn,row,data,token):
        if data.get('tool_version') and data['tool_version']!=tool_registry.version():
            raise OrgError('TASK_CHANGED',409)
        c=self.c;room=row['room_id'];snap=c.authority.snapshot(token,room,room,write=True)
        if not snap['personal'] or not snap['manager'] or snap['actor']!=row['actor'] or snap['fingerprint']!=row['binding']:
            raise OrgError('FORBIDDEN',403)
        if c.authority.audience(snap)!=data['audience']:raise OrgError('TASK_CHANGED',409)
        resume = data.get('resume_plan_sequence')
        self.service.execution.plan(conn,token,room,room,row['id'],digest(data['plan']),
                                    **({'resume_sequence': resume} if resume is not None else {}))
        if c.context.effective(conn,room,room,snap)[0]!=data['context_digest']:raise OrgError('TASK_CHANGED',409)
        control=self.service.execution.control(token,room,room)
        if control['state']!='active' or control['revision']!=data['control_revision']:raise OrgError('TASK_EXECUTION_STOPPED',409)
        from .channel_ai_natural import NaturalTasks
        event,_,states=NaturalTasks(self.service).event(token,room,data['event'],snap)
        if digest(states.get(('co.guduu.personal.task',''),{}).get('content'))!=data['task_description_digest']:raise OrgError('TASK_CHANGED',409)
        if digest(event['content'])!=data['event_digest']:raise OrgError('TASK_CHANGED',409)
        for reference in data.get('input_references',[]):artifact_inputs.resolve(self,conn,token,snap,reference)
        return snap
    def start(self,token,room,identity,authorization):
        c=self.c
        if not self.ready():raise OrgError('TASK_WORKER_UNAVAILABLE',503)
        with c.engine.begin() as conn:
            current=c.lock(conn,room,room)
            permission=conn.execute(select(turns).where(*c.where(turns,room,room),turns.c.id==authorization)).mappings().one()
            granted=c.open(permission)
            if (permission['status']!='succeeded' or permission['sequence']!=current['sequence'] or
                granted.get('task_intent') not in {'confirm','continue','execute'} or granted.get('semantic_target')!=identity):raise OrgError('FORBIDDEN',403)
            old=self.row(conn,room,identity)
            if old:
                data=c.open(old)
                if granted['task_intent']!='continue' or old['state'] not in PAUSED|{'stopped'}:raise OrgError('TASK_CHANGED',409)
                if data.get('terminal_stop_unknown') or old['state']=='stopped' and data.get('terminal_stop_unknown') is not False:raise OrgError('TASK_AI_UNCERTAIN',409)
                if data.get('billing')=='unknown':raise OrgError('TASK_AI_UNCERTAIN',409)
                if permission['actor']!=old['actor'] or permission['binding']!=old['binding']:raise OrgError('FORBIDDEN',403)
                if self.row(conn,room)['id'] != identity:raise OrgError('TASK_CHANGED',409)
                data['resume_plan_sequence'] = permission['sequence']
                self.guard(conn,old,data,token)
                data['continuation_instruction']=granted.get('text','')
                usage_observation.merge(data, granted)
                data.update(token=token,sequence=current['sequence'],deadline=c.clock()+WINDOW_SECONDS,window_tokens=0,
                    decision_errors=0,reason='',pause_event=None)
                if data.get('budget_quote'):
                    data['reason']='需要確認任務預算；已有成果保留。'
                    self.save(conn,old,data,'budget');return
                self.save(conn,old,data,'ready');return
            if granted['task_intent'] not in {'confirm','execute'}:raise OrgError('TASK_CHANGED',409)
            turn=conn.execute(select(turns).where(*c.where(turns,room,room),turns.c.id==identity)).mappings().one()
            saved=c.open(turn);plan=saved['result']['plan']
            snap,plan=self.service.execution.plan(conn,token,room,room,identity,digest(plan))
            if permission['actor']!=snap['actor'] or permission['binding']!=snap['fingerprint']:raise OrgError('FORBIDDEN',403)
            control=self.service.execution.control(token,room,room)
            if control['state']!='active':raise OrgError('TASK_EXECUTION_STOPPED',409)
            from .channel_ai_natural import NaturalTasks
            event,_,states=NaturalTasks(self.service).event(token,room,granted['event'],snap)
            # Only URLs literally supplied by this human in visible task dialogue.
            texts=[c.open(t)['text'] for t in c.rows(conn,room,room) if t['actor']==snap['actor'] and t['binding']==snap['fingerprint']]
            urls=sorted({url.rstrip('.,;!?。；，！？') for url in re.findall(r'https://[^\s<>"\]\)]+','\n'.join(texts))})[:32]
            references=[]
            previous_job=self.row(conn,room)
            if previous_job:
                previous_data=c.open(previous_job)
                if (previous_data['audience']==c.authority.audience(snap) and previous_data['context_digest']==saved['context_digest']):
                    # Preserve immutable history: repeated revisions must not evict an
                    # unchanged deliverable or the original budget source. Prompt
                    # summaries remain bounded separately in document_context.
                    references=tool_registry.documents(previous_data)
            if not references and saved.get('source'):
                references=[a for a in saved['source'].get('artifacts',[]) if all(k in a for k in ('id','title','content','sha256'))]
            # Cross-task inputs require explicit selection for each new plan.
            references=[a for a in references if not a.get('source_task')]
            input_references=saved.get('input_references',[])
            for reference in input_references:
                artifact=artifact_inputs.resolve(self,conn,token,snap,reference)
                references=[a for a in references if a['id']!=artifact['id']]+[artifact]
            for prior in conn.execute(select(jobs).where(*self.where(room),jobs.c.state.in_(ACTIVE|PAUSED))).mappings():
                previous=c.open(prior);previous.update(token='',reason='已由新計劃替代。');self.save(conn,prior,previous,'stopped')
            now=int(c.clock());row=dict(**c.values(room,room),id=identity,actor=snap['actor'],binding=snap['fingerprint'])
            data=dict(usage_records={},usage_historical_gap=False,usage_legacy_total=0,token=token,event=granted['event'],event_digest=digest(event['content']),plan=plan,
                task_description_digest=digest(states.get(('co.guduu.personal.task',''),{}).get('content')),
                audience=c.authority.audience(snap),context_digest=saved['context_digest'],control_revision=control['revision'],
                sequence=current['sequence'],deadline=now+WINDOW_SECONDS,window_tokens=0,total_tokens=0,
                quality=quality.create(plan),input_references=input_references,phase='act',remaining=[x['title'] for x in plan['steps']],notes='',steps=[],references=references,allowed_urls=urls,
                pending=None,reason='',billing='not_sent',pause_event=None,
                tool_version=tool_registry.version(),loaded_skills=['guduu-task'])
            usage_observation.merge(data, saved)
            usage_observation.merge(data, granted)
            revision=uuid.uuid4().hex
            task_state_events.append(data,None,'ready',identity,revision,now)
            conn.execute(insert(jobs).values(**row,state='ready',version=revision,updated_at=now,document=c.seal(row,data)))
    def pause_for_message(self,token,room,event):
        c=self.c
        with c.engine.begin() as conn:
            c.lock(conn,room,room);row=self.row(conn,room)
            snap=c.authority.snapshot(token,room,room,write=True)
            if not row or not snap['manager'] or row['actor']!=snap['actor'] or row['binding']!=snap['fingerprint'] or row['state'] not in ACTIVE:return
            data=c.open(row)
            coding_uncertain='guduu-coding' in data.get('loaded_skills',[])
            if 'guduu-coding' in data.get('loaded_skills',[]) and hasattr(c,'coding_request'):
                try:coding_uncertain=c.coding_request(token,room,uuid.uuid4().hex,'guduu.coding.stop',{},event).get('state')!='stopped'
                except Exception:coding_uncertain=True
            data.update(terminal_stop_unknown=coding_uncertain,wait_cause='input',
                reason=('收到新要求，已暫停規劃；終端停止結果待核對。' if coding_uncertain else '收到新要求，已暫停推進並保留成果。'),pause_event=event)
            self.save(conn,row,data,'paused')
    def control(self,token,room,identity,action,revision=None):
        c=self.c
        # Serialize the ownership/state check and workspace stop with task changes.
        # Historical/text-only jobs must never stop another workspace command.
        with c.engine.begin() as conn:
            c.lock(conn,room,room);row=self.row(conn,room,identity)
            if not row:return False
            data=c.open(row);snap=c.authority.snapshot(token,room,room,write=True)
            if snap['actor']!=row['actor'] or not snap['manager'] or snap['fingerprint']!=row['binding']:raise OrgError('FORBIDDEN',403)
            if action=='accept':
                self.guard(conn,row,data,token)
                if row['state']!='delivered' or revision!=row['version']:raise OrgError('TASK_CHANGED',409)
                data.update(token='',reason='你已驗收當前成果。');self.save(conn,row,data,'accepted')
            else:
                if row['state'] not in ACTIVE|PAUSED:return True
                coding_uncertain='guduu-coding' in data.get('loaded_skills',[])
                if 'guduu-coding' in data.get('loaded_skills',[]) and hasattr(c,'coding_request'):
                    try:coding_uncertain=c.coding_request(token,room,uuid.uuid4().hex,'guduu.coding.stop',{}).get('state')!='stopped'
                    except Exception:coding_uncertain=True
                data.update(token='',terminal_stop_unknown=coding_uncertain,reason=('任務推進已停止，終端停止結果待核對；已有成果保留。' if coding_uncertain else '執行已停止，已有成果保留。'));self.save(conn,row,data,'stopped')
            return True
    def budget(self,token,room,identity,revision,operation,quote_id=None,quote_revision=None):
        c=self.c
        with c.engine.begin() as conn:
            current=c.lock(conn,room,room);row=self.row(conn,room,identity)
            if not row:raise OrgError('TASK_CHANGED',409)
            data=c.open(row)
            snap=c.authority.snapshot(token,room,room,write=True)
            if not snap['manager'] or row['actor']!=snap['actor'] or row['binding']!=snap['fingerprint']:raise OrgError('FORBIDDEN',403)
            if current['sequence']!=data['sequence']:raise OrgError('TASK_CHANGED',409)
            approval=[quote_id,quote_revision]
            if operation=='confirm' and data.get('budget_approval')==approval:
                self.guard(conn,row,data,token);return
            if row['version']!=revision or row['state']!='budget' or not data.get('budget_quote') or not data.get('pending') or data.get('billing')=='unknown':raise OrgError('TASK_CHANGED',409)
            self.guard(conn,row,data,token)
            budget=data['budget_quote']
            if operation=='confirm' and approval!=[budget['quote']['id'],budget['quote']['revision']]:raise OrgError('TASK_CHANGED',409)
            result=c.agent_budget(token,budget['generation'],operation,quote_id,quote_revision)
            self.guard(conn,row,data,token)
            if operation=='confirm':
                if not result['confirmed']:raise OrgError('TASK_CHANGED',409)
                # The old receipt describes the pre-approval limit. Hide that
                # snapshot until the next receipt supplies current ledger data.
                data.pop('task_budget',None)
                data.update(token=token,budget_quote=None,budget_approval=approval,reason='',deadline=c.clock()+WINDOW_SECONDS,window_tokens=0)
                self.save(conn,row,data,'ready')
            else:
                if result['quote'] is not None:data['budget_quote']=dict(generation=budget['generation'],quote=result['quote'])
                self.save(conn,row,data,'budget')

    def view(self,token,room,identity=None):
        c=self.c;snap=c.authority.snapshot(token,room,room)
        with c.engine.connect() as conn:row=self.row(conn,room,identity)
        if not row:return None
        data=c.open(row)
        if not c.authority.visible(snap,data['audience']):return None
        resolved_inputs=[]
        with c.engine.connect() as conn:
            for reference in data.get('input_references',[]):resolved_inputs.append(artifact_inputs.resolve(self,conn,token,snap,reference))
        own=snap['manager'] and snap['actor']==row['actor'] and snap['fingerprint']==row['binding']
        if own and (row['state'] in ACTIVE or self.authentication_recoverable(row,data)) and token!=(data.get('renewed_credential') or {}).get('token',data['token']):
            try:self.renew_credential(token,room,row['id'])
            except OrgError:pass  # Changed execution authority must not renew it.
        state=row['state']
        if state=='running' and c.clock()-row['updated_at']>MODEL_LEASE_SECONDS:state='uncertain'
        reason=data['reason']
        available=self.ready() if state in ACTIVE else True
        if state in ACTIVE and not available:reason='任務服務暫不可用，已保存進度，等待恢復。'
        visible_steps=[]
        for step in data['steps'][-100:]:
            visible={'artifact':None,**{k:step[k] for k in ('title','status','started_at','finished_at') if k in step}}
            artifact=step.get('artifact')
            if artifact and artifact.get('kind','document' if step['tool'] in ('draft','finish','ask') else 'receipt')=='document':
                visible['artifact']=artifact
            visible_steps.append(visible)
        documents=tool_registry.documents(data)
        own_documents=[a for a in documents if not a.get('source_task')]
        artifacts=[{k:a.get(k) for k in ('id','title','content','sha256','parent')} for a in own_documents[-100:]]
        return dict(usage=usage_observation.view(data),followup_available=own and bool(getattr(self.service,'task_inbox_available',False)),waiting=task_waiting.projection(data,state),observation=task_state_events.projection(row,data,state,available),quality=quality.display(data),input_references=[dict(title=a['title'],**a['source_task'],status=a.get('source_status'),has_newer=a.get('source_has_newer',False)) for a in resolved_inputs],artifacts=artifacts,artifacts_total=len(own_documents),turn_id=row['id'],state=state,can_continue=own and not (data.get('budget_quote') and state=='budget') and state in PAUSED|{'stopped'} and (state!='stopped' or data.get('terminal_stop_unknown') is False) and not data.get('terminal_stop_unknown') and (not data.get('quality') or data['quality']['stage']!='blocked') and data.get('billing')!='unknown',
            task_budget=data.get('task_budget') if own else None,
            budget_quote=data.get('budget_quote') if own and state=='budget' else None,
            can_accept=own and state=='delivered',task_revision=row['version'],
            run={'steps':visible_steps},
            agent={'phase':data['phase'],'remaining':data['remaining'],'reason':reason,'server_owned':True,
                   'completed_steps':len(data['steps']),'deadline':int(data['deadline'])})
    def context(self,conn,token,room,snap):
        row=self.row(conn,room)
        if not row:return None
        data=self.c.open(row)
        if any(data['audience'].get(a)!=binding for a,binding in self.c.authority.audience(snap).items()):return None
        try:
            for reference in data.get('input_references',[]):artifact_inputs.resolve(self,conn,token,snap,reference)
        except OrgError:return None
        # New planning must not silently turn prior cross-task inputs into its
        # own outputs or bypass the explicit reference picker.
        artifacts=[a for a in tool_registry.documents(data) if not a.get('source_task')]
        return dict(turn_id=row['id'],task_revision=row['version'],artifacts=[dict(a,content=a['content'][:1800]) for a in artifacts[-2:]],
                    notes=data['notes'],remaining=data['remaining'],approved_plan=data['plan'])
    def decision(self,value):
        if type(value)is not dict or set(value)!={'action','title','content','argument','remaining','notes'}:raise ValueError('decision_schema')
        if value['action'] not in {'tool','draft','calculate','read_url','search_context','inspect','review','finish','ask'}:raise ValueError('unknown_tool')
        if value['action'] in ('tool','review') and type(value['argument']) in (dict,list):
            value=dict(value,argument=compact(value['argument']))
        if type(value['content'])is str and len(value['content'])>10000:
            raise ValueError(f"document_content_too_long: No tool ran. The rejected content contains {len(value['content'])} characters; the maximum is 10000. Produce a concise replacement targeting at most 4500 characters (about 550 English words). Preserve every required exercise, example, count and timing; remove repetition and shorten explanations. Do not truncate or append beyond the same document limit.")
        for k,limit in [('title',200),('content',10000),('argument',12000 if value['action'] in ('tool','review') else 2000),('notes',3000)]:
            if type(value[k])is not str or len(value[k])>limit:raise ValueError('decision_schema')
        if not value['title'].strip() or type(value['remaining'])is not list or len(value['remaining'])>32 or any(type(x)is not str or not 1<=len(x)<=300 for x in value['remaining']):raise ValueError('decision_schema')
        if value['action'] in {'draft','finish','ask'} and not value['content'].strip():raise ValueError('empty_result')
        return value
    def tick(self):
        """One job per tick, database lease prevents concurrent worker execution."""
        c=self.c;now=int(c.clock())
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        with c.engine.begin() as conn:
            constructor=pg_insert if conn.dialect.name=='postgresql' else sqlite_insert
            conn.execute(constructor(health).values(namespace=c.tasks.service.namespace,server_name=c.tasks.verifier.server_name,updated_at=now)
                .on_conflict_do_update(index_elements=['namespace','server_name'],set_={'updated_at':now}))
            candidate=conn.execute(select(jobs).where(jobs.c.namespace==c.tasks.service.namespace,
                jobs.c.server_name==c.tasks.verifier.server_name,or_(jobs.c.state=='ready', (jobs.c.state=='running') & (jobs.c.updated_at<now-MODEL_LEASE_SECONDS))).order_by(jobs.c.updated_at).limit(1)).mappings().first()
        if not candidate:return 'idle'
        room=candidate['room_id']
        with c.engine.begin() as conn:
            current=c.lock(conn,room,room);row=self.row(conn,room,candidate['id']);data=c.open(row)
            if row['state']=='running':
                if now-row['updated_at']<MODEL_LEASE_SECONDS:return 'busy'
                # Same durable request ID reads an existing provider receipt; never a new inference.
                self.save(conn,row,data,'ready');return 'recovering'
            if row['state']!='ready':return 'changed'
            if current['sequence']!=data['sequence']:
                data['wait_cause']='input';data['reason']='有新的對話，請確認後繼續。';self.save(conn,row,data,'paused');return 'paused'
            if c.clock()>=data['deadline'] or data['window_tokens']>=WINDOW_TOKENS:
                data['wait_cause']='window';data['reason']='本輪運行時間或用量達到上限，進度已保存。可確認繼續。';self.save(conn,row,data,'budget');return 'budget'
            wait=data.get('auth_wait')
            if wait:
                fresh=data.get('renewed_credential') or {}
                if (wait.get('scope')!=credential_scope(data) or c.clock()>=wait['until']):
                    data.pop('auth_wait',None)
                    data['wait_cause']='authentication'
                    data['reason']=('The model result is saved. ' if data.get('pending') and data.get('billing')=='reported' else 'Progress is saved. ')+'Sign-in renewal is incomplete; restore sign-in before continuing.'
                    self.save(conn,row,data,'paused');return 'paused'
                if (fresh.get('scope')!=wait['scope'] or not isinstance(fresh.get('token'),str) or
                        hashlib.sha256(fresh['token'].encode()).hexdigest()==wait['token_hash']):
                    return 'waiting_auth'
            try:snap=self.worker_guard(conn,row,data)
            except Exception as exc:
                if getattr(exc,'code',None)=='FOREGROUND_CHAT_ACTIVE':
                    data['reason']='Waiting for the foreground conversation to finish.'
                    self.save(conn,row,data,'ready');return 'foreground_wait'
                if not wait and getattr(exc,'code',None)=='LOGIN_REQUIRED' and self.await_fresh_credential(conn,row,data,cached_result=False):return 'ready'
                data.pop('auth_wait',None)
                data['wait_cause']='authority';data['reason']='權限、登錄或任務上下文需要重新確認。';self.save(conn,row,data,'paused');return 'paused'
            data.pop('auth_wait',None)
            if data.get('quality',{}).get('stage')=='blocked':
                data['wait_cause']='review';data['reason']=data['quality']['reason'];self.save(conn,row,data,'waiting');return 'waiting'
            data.setdefault('tool_version',tool_registry.version())
            data.setdefault('loaded_skills',['guduu-task'])
            if not data['pending']:
                if repeated_document_reads(data):
                    data['wait_cause']='review';data['reason']='Document reads repeated without new evidence or edits. Saved documents are preserved; automatic retries have stopped.'
                    self.save(conn,row,data,'waiting');return 'waiting'
                artifacts=document_context(data)
                last=receipt_context(data['steps'][-1] if data['steps'] else None)

                payload=dict(latest=data.get('continuation_instruction') or 'Decide the next action for the approved task.',history=[],latest_plan={'summary':data['plan']['summary']},
                    goal=data['plan']['goal'],acceptance=data['plan']['acceptance'],phase=data['phase'],
                    remaining=data['remaining'],notes=data['notes'],artifacts=artifacts[-32:],
                    last_receipt=last,allowed_urls=data['allowed_urls'],
                    verification=dict(pending_document_reads=pending_document_reads(data,require_multiple=not bool(data.get('quality')))[:12],
                        rule='Before finish, fully read every latest saved document with guduu.artifacts.read. Resume each pending id at its offset. After edits, read the new version again. Compare all documents against the approved goal and acceptance; preserve specified roles, quantities, costs and timings. A write receipt or generated summary does not establish consistency.'),
                    tools=tool_registry.tool_index(),skills=tool_registry.index(),
                    loaded_skills=[tool_registry.skill(name) for name in data['loaded_skills']])
                if data.get('quality'):
                    payload['delivery_check']=quality.prompt(data)
                    payload['review_budget_scope']={'plan':row['id'],'active':data['quality']['stage']!='drafting'}
                    payload['input_references']=data.get('input_references',[])
                readback=readback_documents_context(data)
                if readback:
                    payload['readback_documents']=readback
                    payload['revision_rule']='All readback_documents are complete verified saved bodies. Compare them together; do not reread unchanged pages already included. Source documents are read-only: create a revised output without changing the source. Preserve specified exercises, counts and timing, then read back the new output.'
                    # The complete body already includes the last page. Avoid
                    # spending the bounded envelope on that page twice.
                    if last and last.get('artifact'):
                        try:
                            page=json.loads(last['artifact']['content'])
                            if page.get('id',page.get('artifact'))in {doc['id'] for doc in readback} and 'text' in page:
                                page.pop('text');page['text_in']='readback_documents[].content (match document id, use offset and next_offset for this page)'
                                payload['last_receipt']=dict(last,artifact=dict(last['artifact'],content=compact(page)))
                        except (ValueError,TypeError,AttributeError):pass
                # Once all comparison bodies are available, focus document work
                # on the exact evidence and installed artifact workflow. Keep the
                # normal discovery path for incomplete reads or other workflows.
                if (len(readback)>=2 and not pending_document_reads(data,require_multiple=False)
                        and set(data['loaded_skills'])<= {'guduu-task','guduu-artifacts'}
                        and data.get('quality',{}).get('stage') in ('drafting','repairing')):
                    payload={key:payload[key] for key in ('latest','goal','acceptance','readback_documents','revision_rule','phase')}
                    if last and last.get('status') != 'completed':
                        # Rejected arguments can contain a duplicate of the entire draft.
                        # Keep the failure and both verified bodies in the decision context.
                        payload['last_failure'] = {k: last[k] for k in ('title', 'status', 'tool', 'error') if k in last}
                    payload['artifact_workflow']='Revise existing: argument={"name":"guduu.artifacts.revise","arguments":{"id":"<id>","sha256":"<hash>","title":"<title>"}}. Markdown goes in outer content. Patch also needs unique before. Writes preserve parents.'
                    payload['tools']=[t for t in tool_registry.tool_index() if t['name'].startswith('guduu.artifacts.') or t['name']=='guduu.tools.list']
                    payload['delivery_check']={key:value for key,value in quality.prompt(data).items() if key!='instructions'}
                    payload['document_write_limits']={'maximum_characters':10000,'target_characters':8000,'english_word_target':1000,'rule':'Keep every required exercise, concrete example, count and timing. Shorten exposition and repeated instructions, not requirements. Appending does not bypass the total document limit. Never truncate.'}
                    if last and str(last.get('error', '')).startswith('document_content_too_long:'):
                        payload['document_write_limits'].update(target_characters=4500, english_word_target=550)
                    payload['next']='Revise only the requested document with a registered tool; unchanged source documents stay read-only. After saving and reading the new version, return finish to begin the separate full delivery review. Do not claim completion before that review.'
                    parent = pending_child_parent(data)
                    if parent:
                        revision_call = dict(name='guduu.artifacts.revise',
                                             arguments={k:parent[k] for k in ('id','sha256','title')})
                        payload['required_child_revision'] = revision_call
                        word_range = quality.strict_english_word_range(data['plan'])
                        if word_range:
                            payload['document_write_limits']['english_word_target'] = sum(word_range) // 2
                            payload['document_write_limits']['exclusive_english_word_range'] = word_range
                        payload['next'] = ('Return action=tool with this exact required_child_revision as argument. '
                                           'Place the complete revised Markdown in outer content. '
                                           'A standalone draft has no parent and cannot satisfy this requirement.')

                # Reading is evidence collection, not comparison. Sending a
                # completed source body beside every subsequent page needlessly
                # exhausts the envelope before the second document can be read.
                # Bodies remain immutable in the journal; only this read request
                # uses identities/cursors. Full-body comparison and review above
                # remain mandatory once the gap-free reads are complete.
                read_only=None
                unread=pending_document_reads(data,require_multiple=False)
                if (unread and len(quality.context_documents(data))>=2
                        and set(data['loaded_skills'])<= {'guduu-task','guduu-artifacts'}
                        and data.get('quality',{}).get('stage') in ('drafting','repairing','checking')):
                    payload={key:payload[key] for key in ('latest','goal','acceptance','phase','verification','delivery_check','review_budget_scope')}
                    read_only=unread[0]
                    payload['documents']=[{key:doc.get(key) for key in ('id','title','sha256','parent','source_task')}
                        for doc in quality.context_documents(data)]
                    payload['verification']['pending_document_reads']=unread
                    payload['tools']=[t for t in tool_registry.tool_index() if t['name']=='guduu.artifacts.read']
                    payload['next']='Evidence collection only: read the first pending document at its exact offset with guduu.artifacts.read. Complete saved bodies will be provided together after all pending pages are read. Do not edit, compare, review or finish from this metadata-only request.'
                    if last and last.get('status')!='completed':payload['last_failure']=last
                review_signature=None
                if data.get('quality',{}).get('stage')=='checking':
                    reviewed=review_document_context(data)
                    if reviewed is not None:
                        # Isolate judgment from earlier self-claims and partial
                        # receipts. Never drop a body to make a check fit.
                        payload={key:payload[key] for key in ('goal','acceptance','phase','delivery_check','review_budget_scope')}
                        payload.update(latest='Compare the complete saved documents below against every requirement. Return review; do not infer consistency from titles, introductions, or earlier claims.',
                            review_documents=reviewed,input_references=data.get('input_references',[]))
                        parent = quality.required_child_parent(data)
                        if parent:
                            payload['required_parent_id'] = parent['id']
                            payload['lineage_check'] = ('Evaluate the template requirements against its child shown by parent ID. '
                                'A standalone draft is retained history, not the required template. Verify the original plan independently.')
                        review_signature=quality.signature(data)
                prompt=compact(payload)
                if review_signature and (len(prompt)>PROMPT_CHARS or len(prompt.encode())>PROMPT_BYTES):
                    data['wait_cause']='context';data['reason']='Complete delivery evidence exceeds this review capacity. Documents are preserved; no partial-context approval was attempted.'
                    self.save(conn,row,data,'waiting');return 'waiting'
                # Reduce previews before dropping any current document identity.
                if len(prompt)>PROMPT_CHARS or len(prompt.encode())>PROMPT_BYTES:
                    payload['artifacts']=[{k:v for k,v in a.items() if k!='summary'} for a in payload.get('artifacts',[])]
                    prompt=compact(payload)
                while payload.get('artifacts') and (len(prompt)>PROMPT_CHARS or len(prompt.encode())>PROMPT_BYTES):
                    payload['artifacts'].pop(0);prompt=compact(payload)
                if len(prompt)>PROMPT_CHARS or len(prompt.encode())>PROMPT_BYTES:
                    data['wait_cause']='context';data['reason']='任務上下文達到本輪容量，需要整理要求後繼續。';self.save(conn,row,data,'waiting');return 'waiting'
                data['pending']={'id':uuid.uuid4().hex,'prompt':prompt}
                if 'required_child_revision' in payload:
                    data['pending']['child_revision'] = payload['required_child_revision']
                if read_only:data['pending']['document_read']=read_only
                if review_signature:data['pending']['review_signature']=review_signature
            self.save(conn,row,data,'running');row=self.row(conn,room,row['id']);lease=row['version']
        receipt=None;failure_stage='model'
        try:
            pending=data['pending']
            if not self.record_usage(room,row['id'],pending['id'],None,lease,data):return 'superseded'
            receipt=c.agent_generate(data['token'],room,data['event'],'task',pending['id'],pending['prompt'])
            self.record_usage(room,row['id'],pending['id'],receipt,lease,data)
            # A known, durable receipt may contain a fully received answer
            # withheld by the final permission check. Query the SAME request
            # once with a refreshed, fully checked bearer; never new inference.
            if receipt['state']=='uncertain' and receipt['billing']=='reported':
                previous_token=data['token']
                with c.engine.begin() as conn:
                    c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                    if live['version']!=lease or live['state']!='running':return 'superseded'
                    self.worker_guard(conn,live,data)
                if data['token']!=previous_token:
                    receipt=c.agent_generate(data['token'],room,data['event'],'task',pending['id'],pending['prompt'])
                    self.record_usage(room,row['id'],pending['id'],receipt,lease,data)
            data['task_budget']=receipt.get('task_budget')
            if data.get('quality'):
                data['quality']['budget']=receipt.get('review_budget',data['quality'].get('budget'))
            if receipt['state']=='review_limited':
                with c.engine.begin() as conn:
                    c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                    if live['version']!=lease or live['state']!='running':return 'superseded'
                    data['quality'].update(stage='blocked',reason='下一次檢查的最大預留會超過啟動預算的15%上限，已有成果保留；不會自動追加預算。')
                    data.update(pending=None,billing=receipt['billing'],reason=data['quality']['reason'])
                    self.save(conn,live,data,'waiting')
                return 'waiting'
            if receipt['state']=='budget_paused':
                with c.engine.begin() as conn:
                    c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                    if live['version']!=lease or live['state']!='running':return 'superseded'
                    data.update(budget_quote=receipt['budget'],billing=receipt['billing'],
                        reason='本次模型調用尚未發送，需要確認任務預算；已有成果保留。')
                    self.save(conn,live,data,'budget')
                return 'budget'
            if receipt.get('selection_pending') is True:
                with c.engine.begin() as conn:
                    c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                    if live['version']!=lease or live['state']!='running':return 'superseded'
                    data['billing']=receipt['billing']
                    data['selection_rechecks']=data.get('selection_rechecks',0)+1
                    state='ready' if data['selection_rechecks']<3 else 'waiting'
                    data['wait_cause']='authority'
                    data['reason']='Model selection is saved; waiting to recheck channel access before starting this step.'
                    self.save(conn,live,data,state)
                return state
            data.pop('selection_rechecks',None)
            if receipt['state']!='succeeded':raise ValueError('unknown_model_result')
            failure_stage='before_tool'
            try:
                decision=self.decision(_decode(receipt['text']))
                if pending.get('child_revision'):
                    if decision['action'] != 'tool':
                        raise ValueError('child_revision_required')
                    call = tool_registry.decode_call(decision['argument'])
                    tool_name, args = tool_registry.validate(call)
                    bound = pending['child_revision']['arguments']
                    if (tool_name != 'guduu.artifacts.revise' or args['id'] != bound['id']
                            or args['sha256'] != bound['sha256'] or not decision['content'].strip()):
                        raise ValueError('child_revision_required')
                    bounds = quality.strict_english_word_range(data['plan'])
                    if bounds:
                        count = quality.english_word_count(decision['content'])
                        if not bounds[0] < count < bounds[1]:
                            raise ValueError(f'child_word_count: {count} English words; required strictly between {bounds[0]} and {bounds[1]}.')
                if pending.get('document_read'):
                    if decision['action']!='tool':raise ValueError('document_read_required')
                    call=tool_registry.decode_call(decision['argument'])
                    if type(call)is not dict or type(call.get('arguments'))is not dict:raise ValueError('document_read_required')
                    cursor=pending['document_read']
                    if (call['name']!='guduu.artifacts.read' or call['arguments'].get('id')!=cursor['id']
                            or call['arguments'].get('offset',0)!=cursor['offset']):
                        raise ValueError('document_read_required')
            except (ValueError,TypeError,KeyError,ToolError) as exc:
                with c.engine.begin() as conn:
                    c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                    if live['version']!=lease or live['state']!='running':return 'superseded'
                    self.worker_guard(conn,live,data)
                    diagnostic=str(exc) if str(exc).startswith('document_content_too_long:') else None
                    state=rejected_decision(data,receipt,int(c.clock()),diagnostic)
                    if pending.get('child_revision'):
                        data['steps'][-1]['error']='child_revision_required: Use the supplied parent ID and digest with artifacts.revise and put Markdown in outer content.'
                        if str(exc).startswith('child_word_count:'):
                            data['steps'][-1]['error']=str(exc)
                    if pending.get('document_read'):
                        data['steps'][-1]['error']='document_read_required: No tool ran. Read the exact pending document id and offset before editing or reviewing.'
                    self.save(conn,live,data,state)
                return state
            data['decision_errors']=0
            # Recheck the lease and live permission BEFORE any read tool.
            with c.engine.begin() as conn:
                c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                if live['version']!=lease or live['state']!='running':return 'superseded'
                self.worker_guard(conn,live,data)
            action=decision['action'];content=decision['content'];argument=decision['argument']
            checking=data.get('quality')
            begin_after_save=False
            # A premature review requests the transition, not acceptance of a
            # report generated before the checked document version was bound.
            if checking and action in ('finish','review') and checking['stage'] in ('drafting','repairing'):
                if action=='finish' and checking['stage']=='drafting' and not quality.outputs(data) and content.strip():
                    # Execution-only tasks still deliver a saved report. Preserve
                    # that report before checking; never deliver unreviewed text.
                    action='draft';argument='';begin_after_save=True
                else:
                    quality.begin(data)
                    action='inspect';argument='';content='交付檢查已開始，已有成果保留。'
            issue=completion_issue(data,decision) if action=='finish' else None
            if issue:
                # This is a known rejected report, not an unknown tool result.
                # Save usage once and pause without appending a fake deliverable.
                with c.engine.begin() as conn:
                    c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                    if live['version']!=lease or live['state']!='running':return 'superseded'
                    self.worker_guard(conn,live,data)
                    data.update(pending=None,billing=receipt['billing'],reason=issue)
                    if receipt['usage']:
                        used=receipt['usage']['total_tokens'];data['window_tokens']+=used;data['total_tokens']+=used
                    state='waiting' if receipt['billing']=='reported' else 'budget'
                    if state=='budget':data['reason']='本次用量回執尚未確認；完成報告未通過核對，已保留成果。'
                    self.save(conn,live,data,state)
                return state
            error=None;tool_call=None;tool_result=None;new_document=None
            # Once a tool may have run, its effects must never be replayed from
            # a cached decision merely because committing the receipt failed.
            failure_stage='after_tool'
            try:
                if action=='review':
                    if pending.get('review_signature')!=quality.signature(data):raise ValueError('review_context_incomplete')
                    quality.report(data,argument)
                    content=compact(data['quality']['checks'])
                elif action=='tool':
                    tool_call=tool_registry.decode_call(argument)
                    if tool_call['name'] in tool_registry.WRITES:
                        source=next((a for a in tool_registry.documents(data) if a['id']==tool_call['arguments'].get('id')),None)
                        if source and source.get('source_task'):raise ToolError('source_is_read_only')
                        if not quality.write_allowed(data,tool_call['name'],tool_call['arguments']):raise ToolError('review_write_not_allowed')
                    if checking and checking['stage'] in ('checking','passed') and tool_call['name'] in ('guduu.coding.terminal','guduu.coding.resume'):raise ToolError('review_execution_not_allowed')
                    # Artifact operations only stage an in-memory document;
                    # this transaction below is their sole durable write.
                    # A failed final guard can safely retrieve the same model
                    # receipt and recompute them after explicit continuation.
                    if tool_call['name'].startswith('guduu.artifacts.'):
                        failure_stage='before_local_commit'
                    def read_context():
                        with c.engine.connect() as conn:
                            snap=self.worker_guard(conn,row,data)
                            return c.context.effective(conn,room,room,snap)
                    def describe_channel():
                        from .channel_ai_natural import NaturalTasks
                        with c.engine.connect() as conn:snap=self.worker_guard(conn,row,data)
                        _,_,states=NaturalTasks(self.service).event(data['token'],room,data['event'],snap)
                        return dict(room=room,name=states.get(('m.room.name',''),{}).get('content',{}).get('name',''),
                            topic=states.get(('m.room.topic',''),{}).get('content',{}).get('topic',''),
                            task=states.get(('co.guduu.personal.task',''),{}).get('content'),scope='current_personal_task')
                    tool_result,new_document=tool_registry.execute(tool_call,content,data,
                        read_context=read_context,describe_channel=describe_channel,
                        coding=lambda name,args:c.coding_request(data['token'],room,pending['id'],name,args,data['event']))
                    content=compact(tool_result)
                elif action=='calculate':content=argument+' = '+calculate(argument)
                elif action=='read_url':content=compact(read_url(argument,data['allowed_urls']))
                elif action=='draft' and checking and checking['stage']!='drafting':raise ToolError('review_write_not_allowed')
                elif action=='inspect' and argument:
                    identifier,_,offset_text=argument.partition(':')
                    offset=int(offset_text) if offset_text else 0
                    if not 0<=offset<=48000:raise ToolError('invalid_offset')
                    available_artifacts=[*data.get('references',[]),*[s['artifact'] for s in data['steps'] if s.get('artifact')]]
                    artifact=next((a for a in available_artifacts if a['id']==identifier),None)
                    if artifact is None:raise ToolError('artifact_not_found')
                    content=compact({'artifact':identifier,'offset':offset,'text':artifact['content'][offset:offset+1600],
                        'next_offset':offset+1600 if len(artifact['content'])>offset+1600 else None})
                elif action=='search_context':
                    with c.engine.connect() as conn:
                        snap=self.worker_guard(conn,row,data);_,context=c.context.effective(conn,room,room,snap)
                    chunks=compact(context).split('},');matches=[x for x in chunks if argument.casefold() in x.casefold()]
                    content=('\n'.join(matches)[:9000] if matches else '當前獲准頻道資料中沒有匹配內容。')
            except (ToolError,ValueError,SyntaxError,OSError,http.client.HTTPException) as exc:
                error=str(exc) if isinstance(exc,ToolError) else str(exc) if action=='review' and re.fullmatch('[a-z_]{1,80}',str(exc)) else 'tool_unavailable'
                content='工具未完成；沒有取得可用結果。'
            with c.engine.begin() as conn:
                current=c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                if live['version']!=lease or live['state']!='running':return 'superseded'
                # An executed tool's receipt must be committed even if a chat
                # arrived meanwhile. Yield before the NEXT action, never replay it.
                self.worker_guard(conn,live,data,yield_to_chat=failure_stage!='after_tool')
                if current['sequence']!=data['sequence']:raise ValueError('new_message')
                if len(content)>10000:
                    if action in ('draft','finish') or new_document:
                        error='document_size_limit';new_document=None
                        content='Document exceeded the saved size limit. Save named parts; existing artifacts are unchanged.'
                    else:content=content[:9900]+'\n[Receipt truncated; inspect the source before relying on it.]'
                artifact=dict(id=uuid.uuid4().hex,title=decision['title'],content=content,sha256=hashlib.sha256(content.encode()).hexdigest(),
                    kind='document' if action=='draft' or (action=='finish' and not checking) else 'receipt')
                if new_document:
                    artifact.update(new_document)
                    quality.record_write(data,artifact)
                    tool_result=dict(tool_result,id=artifact['id'],parent=artifact.get('parent'))
                if not error and isinstance(tool_call,dict) and tool_call.get('name')=='guduu.skills.read':
                    data['loaded_skills']=list(dict.fromkeys([*data['loaded_skills'],tool_result['name']]))
                data['steps'].append(dict(title=decision['title'],status='failed' if error else 'completed',tool=action,argument=argument,
                    started_at=now*1000,finished_at=int(c.clock()*1000),artifact=artifact if not error else None,error=error,
                    receipt=tool_result if new_document else None))
                data.update(remaining=decision['remaining'],notes=decision['notes'] or data['notes'],phase='review',pending=None,billing=receipt['billing'],reason='')
                if receipt['usage']:
                    used=receipt['usage']['total_tokens'];data['window_tokens']+=used;data['total_tokens']+=used
                if begin_after_save and not error:quality.begin(data)
                state='delivered' if action=='finish' and not error else 'waiting' if action=='ask' else 'ready'
                if action=='review' and checking:
                    if error:
                        # Count protocol failures across intervening reads; model
                        # wording changes must not defeat the bounded retry limit.
                        checking['report_errors']=checking.get('report_errors',0)+1
                        if checking['report_errors']>=2:
                            checking.update(stage='blocked',reason='Delivery check could not be validated; saved documents are preserved. No further automatic attempts will run.')
                    else:checking['report_errors']=0
                if action=='review' and data.get('quality',{}).get('stage')=='passed':
                    issue=completion_issue(data,decision)
                    if issue:
                        # Permit one finalization decision only when the model
                        # left a remaining step after all evidence gates passed.
                        can_finalize=bool(decision['remaining']) and completion_issue(data,dict(decision,remaining=[])) is None
                        if can_finalize and not data.get('quality_finalization_pending'):
                            state='ready';data['quality_finalization_pending']=True
                        else:
                            data['quality'].update(stage='blocked',reason=issue);state='waiting'
                        data['reason']=issue
                    else:state='delivered'
                if data.get('quality',{}).get('stage')=='blocked':
                    state='waiting';data['reason']=data['quality']['reason']
                if action=='ask':data['wait_cause']='input';data['reason']=content
                if receipt['billing']=='unknown' and state=='ready':state='budget';data['reason']='本次用量回執尚未確認，已暫停後續調用。'
                loop=usage_observation.loop_reason(data['steps'])
                if state=='ready' and loop:
                    state='waiting';data['reason']=loop
                if len(compact(data).encode())>2000000:state='budget';data['wait_cause']='context';data['reason']='任務記錄達到本輪存儲容量，成果已保存。'
                if state in {'delivered','accepted','stopped'}:data['token']=''
                self.save(conn,live,data,state)
            return state
        except Exception as exc:
            safe_result=bool(receipt and receipt['state']=='succeeded' and failure_stage in {'before_tool','before_local_commit'})
            state='paused' if safe_result else 'uncertain'
            with c.engine.begin() as conn:
                c.lock(conn,room,room);live=self.row(conn,room,row['id'])
                if live['version']==lease and live['state']=='running':
                    data['billing']=receipt['billing'] if receipt else 'unknown'
                    if receipt and receipt['state']=='succeeded' and not safe_result:data['pending']=None
                    code=getattr(exc,'code',None)
                    data['failure_stage']=failure_stage
                    data['failure_code']=code if isinstance(code,str) and re.fullmatch('[A-Z][A-Z0-9_]{0,79}',code) else type(exc).__name__
                    data['reason']=('The model result is saved, but authorization could not be verified. No file changes from this step were saved. Check sign-in and permissions, then continue to retrieve the same result without generating it again.' if safe_result else 'This result needs checking. Progress is saved; the request was not automatically resent.')
                    # A reported receipt can be withheld by the personal
                    # service's final authorization check. Its same-ID lookup
                    # is durable/idempotent and cannot dispatch new inference.
                    # Wait for a late bearer here too, before any tool ran.
                    cached_lookup=bool(receipt and receipt['state']=='uncertain' and
                        receipt['billing']=='reported' and failure_stage=='model')
                    if safe_result and code=='FOREGROUND_CHAT_ACTIVE':
                        # Keep the same durable generation ID. The next tick
                        # reads its receipt; it must never generate again.
                        data['reason']='Waiting for the foreground conversation to finish.'
                        self.save(conn,live,data,'ready');return 'foreground_wait'
                    if (safe_result or cached_lookup) and code=='LOGIN_REQUIRED' and self.await_fresh_credential(conn,live,data):
                        state='ready'
                    else:self.save(conn,live,data,state)
            return state
