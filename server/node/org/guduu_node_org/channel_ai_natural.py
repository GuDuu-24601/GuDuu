# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Human-event-bound natural task dialogue. One attempt, no read-time execution."""
import copy
import logging
import hashlib
import json
import re
import uuid
from urllib.parse import quote, unquote
from sqlalchemy import insert, select, update
from .channel_ai_schema import turns, conversations
from .channel_ai_contract import result as validate_result
from .personal_model_json import decode as _decode
from .service import OrgError
from . import task_usage_observation as usage_observation
from .task_context_selection import select_context

class PlanningBudgetPause(Exception):
    pass


ACTIONS = {'reply', 'plan', 'execute', 'confirm', 'continue', 'stop', 'cancel', 'accept'}


def planning_prompt(payload):
    """Bound the request copy by both transport limits, never stored history.

    Current instructions, plan and execution binding stay intact. Only optional
    older history and artifact previews can be omitted, with visible counts.
    """
    payload=copy.deepcopy(payload)
    execution = payload.get('execution') or {}
    if execution.get('can_continue'):
        payload['resume_existing'] = {
            'action': 'continue', 'target': execution['turn_id'], 'plan': None,
            'when': 'The owner wants to resume the existing execution with its approved scope. '
                    'Compare the request to delivery.approved_plan. A newer proposal can be declined '
                    'while the original execution resumes. A request to create a child revision '
                    'preserves its parent, including when using guduu.artifacts.revise. '
                    'Use this target only for continuation. A new execution requires a null target.'
        }
    counts=dict(history_omitted=0,channel_messages_omitted=0,artifact_previews_omitted=0)
    payload['selection']=counts
    def encode():return json.dumps(payload,ensure_ascii=False)
    def oversized(value):return len(value)>16000 or len(value.encode())>21000
    prompt=encode()
    for values,key in [(payload.get('history',[]),'history_omitted'),
                       (payload.get('channel_history',[]),'channel_messages_omitted'),
                       ((payload.get('delivery') or {}).get('artifacts',[]),'artifact_previews_omitted')]:
        while values and oversized(prompt):
            values.pop(0);counts[key]+=1;prompt=encode()
    if oversized(prompt) and 'resume_existing' in payload:
        del payload['resume_existing']
        prompt = encode()
    if oversized(prompt):raise OrgError('TASK_RUN_CONTEXT_LIMIT',409)
    return prompt


class NaturalTasks:
    def __init__(self, service):
        self.service, self.c = service, service.conversation

    def event(self, token, room, event, snap):
        if type(event) is not str or not re.fullmatch(r'\$[^\s/?#\\\x00-\x1f]{1,254}', event):
            raise OrgError('INVALID_REQUEST')
        c = self.c
        value = c.authority.verifier.transport('/rooms/' + quote(room, safe='') + '/event/' + quote(event, safe=''), token)
        content = value.get('content', {})
        if (value.get('event_id') != event or value.get('type') != 'm.room.message'
                or value.get('unsigned', {}).get('redacted_because') or content.get('msgtype') != 'm.text'
                or 'org.matrix.self_destruct_after' in content or content.get('m.relates_to')
                or c.authority.verifier.address(value.get('sender')) != snap['actor']
                or type(content.get('body')) is not str or not 1 <= len(content['body']) <= 4400):
            raise OrgError('FORBIDDEN', 403)
        directory = c.reply_directory(token, room)
        own = [row for row in directory if row.get('owner') == value['sender']]
        identities = {row.get('user_id') for row in own}
        hint = content.get('co.guduu.personal_task_dispatch.v1', {})
        if hint.get('version') != 1 or hint.get('mode') != 'semantic' or hint.get('target') not in identities:
            raise OrgError('FORBIDDEN', 403)
        states = c.tasks.lifecycle._events(token, room)
        if states.get(('m.room.member', hint['target']), {}).get('content', {}).get('membership') != 'join':
            raise OrgError('FORBIDDEN', 403)
        text = content['body'].strip()
        mention = re.match(r'^\[@(?:\\.|[^\]])+\]\(https://matrix\.to/#/([^\s)]+)\)\s*', text)
        if mention:
            if unquote(mention[1]) != hint['target']:raise OrgError('FORBIDDEN', 403)
            text = text[mention.end():].strip()
        else:
            members = [e for (kind, _), e in states.items() if kind == 'm.room.member'
                       and e.get('content', {}).get('membership') in {'join', 'invite'}]
            if len(members) != 2 or any(e['content']['membership'] != 'join' for e in members):
                raise OrgError('FORBIDDEN', 403)
        if not text or len(text) > 4000:raise OrgError('INVALID_REQUEST')
        return value, text, states

    def send(self, token, room, channel, event, *, cached_only=False):
        c = self.c
        if room != channel or not getattr(c, 'task_generate', None):raise OrgError('DIALOGUE_UNAVAILABLE', 503)
        snap = c.authority.snapshot(token, room, channel, write=True)
        if not snap['personal'] or not snap['manager']:raise OrgError('FORBIDDEN', 403)
        canonical, text, states = self.event(token, room, event, snap)
        task_description=states.get(('co.guduu.personal.task',''),{}).get('content')
        identity = hashlib.sha256(event.encode()).hexdigest()[:32]
        with c.engine.connect() as conn:
            old = conn.execute(select(turns).where(*c.where(turns, room, channel), turns.c.id == identity)).mappings().first()
            if old:
                if old['actor'] != snap['actor'] or old['binding'] != snap['fingerprint'] or c.open(old)['text'] != text:
                    raise OrgError('TASK_REQUEST_CONFLICT', 409)
                document=c.open(old)
                checkpoint=document.get('result_checkpoint')
                if old['status']=='uncertain' and checkpoint:
                    with c.engine.begin() as claim:
                        self.budget_guard(claim,token,room,old,{'budget_checkpoint':checkpoint})
                        changed=claim.execute(update(turns).where(*c.where(turns,room,channel),turns.c.id==identity,turns.c.status=='uncertain',turns.c.document==old['document']).values(status='running'))
                        if changed.rowcount!=1:raise OrgError('TASK_CHANGED',409)
                    return self.complete(token,room,channel,dict(checkpoint,row=dict(old),document=document,cached_only=True))
                return self.service.read(token, room, channel)  # Never repeat inference or continuation.
        if cached_only:raise OrgError('TASK_RESULT_UNAVAILABLE',409)
        stamp = canonical.get('origin_server_ts')
        if type(stamp) not in (int, float) or not 0 <= c.clock()*1000-stamp <= 120000:
            raise OrgError('TASK_CHANGED', 409)
        queued = canonical['content'].get('co.guduu.personal_task_dispatch.v1', {}).get('queue_id')
        if self.service.agent and queued is None:self.service.agent.pause_for_message(token,room,event)
        before = self.service.read(token, room, channel)
        audience = c.authority.audience(snap)
        with c.engine.begin() as conn:
            current = c.lock(conn, room, channel)
            if current['revision'] != before['revision']:raise OrgError('TASK_CHANGED', 409)
            if queued is not None:
                from .task_inbox import TaskInbox
                TaskInbox(self.service).claim(conn,room,queued,text,event,snap)
            # No global busy flag: a later stop may supersede an in-flight request.
            # Each request still has its own durable one-shot receipt and quota gate.
            # Personal tasks retain durable job memory beyond the rolling dialogue window.
            context_digest, context = c.context.effective(conn, room, channel, snap)
            source = (self.service.agent.context(conn,token,room,snap) if self.service.agent else None) or self.service.execution.context(conn, token, room, channel, snap)
            history = []; eligible = set()
            for previous in c.rows(conn, room, channel):
                prior_audience = json.loads(previous['audience'])
                saved = c.open(previous)
                if (previous['status'] == 'succeeded' and all(prior_audience.get(a) == b for a, b in audience.items())
                        and c.context.matches(saved.get('context_digest'), (context_digest, context))):
                    eligible.add(previous['id'])
                    history.append({'user': saved['text'], 'assistant': saved.get('result')})
            history=history[-8:]
            latest_plan=next((t for t in reversed(before['turns']) if t['id'] in eligible and t.get('result') and t['result'].get('plan')),None)
            if latest_plan and any(t.get('task_intent') in {'cancel','stop'} and t.get('semantic_target')==latest_plan['id'] and t['sequence']>latest_plan['sequence'] for t in before['turns']):latest_plan=None
            row = dict(**c.values(room, channel), id=identity, sequence=current['sequence']+1,
                       actor=snap['actor'], binding=snap['fingerprint'], audience=json.dumps(audience),
                       status='running', model='GuDuu', model_revision='natural-tasks-v1', created_at=int(c.clock()))
            document = dict(usage_records={}, usage_historical_gap=False, usage_legacy_total=0, text=text, event=event, source=source, context_digest=context_digest,
                            process=[dict(phase='context_ready', at=int(c.clock()*1000), summary='正在結合對話、當前計劃和執行狀態理解要求。')])
            conn.execute(insert(turns).values(**row, document=c.seal(row, document)))
            conn.execute(update(conversations).where(*c.where(conversations, room, channel))
                         .values(revision=uuid.uuid4().hex, sequence=row['sequence']))
        return self.complete(token,room,channel,dict(row=row, document=document, canonical=canonical, task_description=task_description, snap=snap, before=before, context_digest=context_digest, latest_plan=latest_plan, identity=identity, event=event, text=text, states=states, history=history, context=context, source=source))

    def complete(self,token,room,channel,saved):
        c=self.c
        row,document,canonical,task_description,snap,before,context_digest,latest_plan,identity,event,text,states,history,context,source = (saved.get(k) for k in ['row', 'document', 'canonical', 'task_description', 'snap', 'before', 'context_digest', 'latest_plan', 'identity', 'event', 'text', 'states', 'history', 'context', 'source'])
        status, action, target = 'uncertain', 'reply', None
        advance = None
        try:
            prompt=saved.get('prompt')
            if prompt is None:
                # Include prior Matrix discussion during migration, bounded by EVERY
                # current member's join epoch. This is context, never execution proof.
                since = max((e.get('origin_server_ts', c.clock()*1000) for (kind, _), e in states.items()
                             if kind == 'm.room.member' and e.get('content', {}).get('membership') == 'join'), default=c.clock()*1000)
                nearby = c.authority.verifier.transport('/rooms/'+quote(room,safe='')+'/context/'+quote(event,safe='')+'?limit=12', token)
                channel_history = [{'sender': e.get('sender'), 'text': e['content']['body'][:2000]}
                    for e in reversed(nearby.get('events_before', []))
                    if e.get('type') == 'm.room.message' and e.get('origin_server_ts', 0) >= since
                    and not e.get('unsigned', {}).get('redacted_because') and e.get('content', {}).get('msgtype') == 'm.text'
                    and 'org.matrix.self_destruct_after' not in e.get('content', {}) and type(e.get('content', {}).get('body')) is str][-8:]
                plan_view = {k:latest_plan[k] for k in ('id', 'plan_digest', 'result')} if latest_plan else None
                execution_view = None if not before['execution'] else {k:before['execution'].get(k) for k in ('turn_id','state','can_continue','can_accept','task_revision','agent')}
                payload = dict(latest=text, history=history, channel_history=channel_history,
                               latest_plan=plan_view, execution=execution_view, delivery=source,
                               enabled_context=select_context(context,text), task_channel_description=task_description, execution_available=bool(self.service.agent and self.service.agent.ready()))
                prompt = planning_prompt(payload)
                saved['prompt']=prompt
            if document.get('budget_approval'):
                with c.engine.begin() as conn:self.budget_guard(conn,token,room,row,document)
            usage_observation.record(document, 'planning:'+identity, None, phase='planning')
            receipt = c.task_generate(token, channel, event, 'task', identity, prompt,
                **({'cached_only':True} if saved.get('cached_only') else {}))
            if receipt.get('authorization_pending') is True:
                document['result_checkpoint']={k:saved[k] for k in ('canonical','task_description','snap','before','context_digest','latest_plan','identity','event','text','prompt')}
                document['result_checkpoint']['before']={'execution':before['execution']}
            elif receipt['state']=='succeeded':document.pop('result_checkpoint',None)
            usage_observation.record(document, 'planning:'+identity, receipt, phase='planning')
            if receipt['state']=='budget_paused':
                document['budget_quote']=receipt['budget']
                document['budget_revision']=uuid.uuid4().hex
                document['budget_checkpoint']={k:saved[k] for k in ('row','canonical','task_description','snap','before','context_digest','latest_plan','identity','event','text','prompt')}
                # Retain only the execution binding from the prior view.
                document['budget_checkpoint']['before']={'execution':before['execution']}
                raise PlanningBudgetPause()
            if receipt['state'] != 'succeeded':raise OrgError('DIALOGUE_UNAVAILABLE', 503)
            try:decision = _decode(receipt['text'])
            except Exception:
                plain=receipt['text'].strip()
                if not plain or len(plain)>4000 or plain.startswith(('{','[','```')):raise OrgError('CHANNEL_AI_RESULT_INVALID')
                decision={'action':'reply','target':None,'reply':plain,'plan':None}
            if type(decision) is not dict or set(decision) != {'action','target','reply','plan'}:
                raise OrgError('CHANNEL_AI_RESULT_INVALID')
            action, target = decision['action'], decision['target']
            if type(action) is not str or action not in ACTIONS or target is not None and (type(target) is not str or not re.fullmatch('[a-f0-9]{32}', target)):
                raise OrgError('CHANNEL_AI_RESULT_INVALID')
            answer = validate_result({k:decision[k] for k in ('reply','plan')}, adaptive=bool(self.service.agent))
            if (action in {'plan','execute'}) != (answer['plan'] is not None) or action in {'reply','plan','execute'} and target is not None:
                raise OrgError('CHANNEL_AI_RESULT_INVALID')
            with c.engine.begin() as conn:
                current = c.lock(conn, room, channel)
                live = c.authority.snapshot(token, room, channel, write=True)
                live_event, _, live_states=self.event(token,room,event,live)
                if (live_states.get(('co.guduu.personal.task',''),{}).get('content')!=task_description
                        or live != snap or current['sequence'] != row['sequence']
                        or c.context.effective(conn, room, channel, live)[0] != context_digest
                        or live_event['content'] != canonical['content']):
                    raise OrgError('TASK_CHANGED', 409)
                if action=='execute':
                    if answer['plan']['questions'] or not self.service.agent:raise OrgError('TASK_CHANGED',409)
                    target=identity
                document.update(task_intent=action, semantic_target=target)
                conn.execute(update(turns).where(*c.where(turns,room,channel),turns.c.id==identity)
                             .values(document=c.seal(row,document)))
            if action in {'execute','confirm','stop','accept','cancel'}:answer['reply']=answer['reply'][:3700]
            current_view = self.service.read(token, room, channel)
            current_plan = next((t for t in reversed(current_view['turns']) if t.get('result') and t['result'].get('plan')), None)
            execution = current_view['execution']
            if action in {'confirm','cancel'}:
                if not latest_plan or not current_plan or target != latest_plan['id'] or current_plan.get('plan_digest') != latest_plan['plan_digest'] or current_plan['id'] != target:
                    raise OrgError('TASK_CHANGED',409)
            if action=='execute':
                advance=identity
                answer['reply'] += '\n\n將按這份計劃在服務端推進，逐步檢查結果；運行到本輪上限時會保存進度。'
            elif action == 'confirm':
                if latest_plan['result']['plan']['questions']:raise OrgError('TASK_CHANGED',409)
                if not self.service.agent:raise OrgError('TASK_WORKER_UNAVAILABLE',503)
                advance = target
                answer['reply'] += '\n\n已確認這份計劃，正在準備執行；成果以執行進度為準。'
            elif action in {'continue','stop','accept'}:
                if not execution or not before['execution'] or target != execution['turn_id'] or target != before['execution']['turn_id']:
                    raise OrgError('TASK_CHANGED',409)
                if action == 'continue':
                    if not execution['can_continue']:raise OrgError('TASK_CHANGED',409)
                    advance = target
                elif action == 'stop':
                    if not self.service.agent or not self.service.agent.control(token,room,target,'stop'):
                        self.service.execution.stop(token,room,channel,target)
                    answer['reply'] += '\n\n停止請求已記錄。已發出的調用可能仍在返回，已有成果保留；不會繼續下一步。'
                else:
                    if not execution.get('can_accept') or execution.get('task_revision') != before['execution'].get('task_revision'):raise OrgError('TASK_CHANGED',409)
                    if not self.service.agent or not self.service.agent.control(token,room,target,'accept',execution['task_revision']):
                        self.service.execution.accept(token,room,channel,target,execution['task_revision'])
                    answer['reply'] += '\n\n已記錄你對當前成果的驗收。'
            elif action == 'cancel':
                if execution and execution['turn_id']==target and execution['state'] not in {'stopped','accepted','delivered'}:raise OrgError('TASK_CHANGED',409)
                answer['reply'] += '\n\n當前待執行計劃已取消。'
            document['result'] = answer
            status = 'succeeded'
        except PlanningBudgetPause:
            status='budget_paused';advance=None
        except Exception as exc:
            # Operational category only: never log bearer, prompt or provider body.
            code = getattr(exc, 'code', type(exc).__name__)
            if type(code) is not str or not re.fullmatch('[A-Za-z0-9_]{1,80}', code):
                code = 'UNCLASSIFIED'
            logging.getLogger(__name__).warning('Personal task request %s failed: %s', identity, code)
            advance = None  # Unknown outcomes are read back, never repeated.
        with c.engine.begin() as conn:
            current=c.lock(conn,room,channel)
            if current['sequence']!=row['sequence']:advance=None
            if status=='budget_paused':
                try:self.budget_guard(conn,token,room,row,document)
                except Exception:
                    status='discarded';document.pop('budget_quote',None);document.pop('budget_checkpoint',None)
            phase='done' if status=='succeeded' else 'budget_paused' if status=='budget_paused' else 'failed'
            if not any(step['phase']==phase for step in document['process']):
                document['process'].append(dict(phase=phase,at=int(c.clock()*1000),
                    outcome='本次答覆和任務狀態已保存。' if status=='succeeded' else '計劃生成尚未發送，需要確認預算；原要求已保存。' if status=='budget_paused' else '結果尚未確認，請查看當前計劃和執行進度；未自動重試。'))
            conn.execute(update(turns).where(*c.where(turns,room,channel),turns.c.id==identity)
                         .values(status=status,document=c.seal(row,document)))
        if advance and status == 'succeeded':
            try:self.service.agent.start(token,room,advance,identity)
            except Exception:
                # The plan/answer remain recorded, but no successful launch is implied.
                with c.engine.begin() as conn:
                    c.lock(conn,room,channel)
                    document['result']['reply'] += '\n\n任務未能啟動或恢復，請檢查當前執行狀態；沒有自動重試。'
                    conn.execute(update(turns).where(*c.where(turns,room,channel),turns.c.id==identity).values(document=c.seal(row,document)))
        result = self.service.read(token,room,channel)
        return result

    def budget_guard(self,conn,token,room,row,document,check_execution=True):
        c=self.c;saved=document['budget_checkpoint']
        snap=c.authority.snapshot(token,room,room,write=True)
        if not snap['personal'] or not snap['manager'] or row['actor']!=snap['actor'] or row['binding']!=snap['fingerprint']:
            raise OrgError('FORBIDDEN',403)
        current=c.lock(conn,room,room)
        event,text,states=self.event(token,room,saved['event'],snap)
        if (snap!=saved['snap'] or current['sequence']!=row['sequence'] or text!=saved['text'] or
                event['content']!=saved['canonical']['content'] or
                states.get(('co.guduu.personal.task',''),{}).get('content')!=saved['task_description'] or
                c.context.effective(conn,room,room,snap)[0]!=saved['context_digest']):
            raise OrgError('TASK_CHANGED',409)
        live=self.service.read(token,room,room)['execution'];before=saved['before']['execution']
        bound=lambda value:None if not value else {k:value.get(k) for k in ('turn_id','state','task_revision')}
        if check_execution and bound(live)!=bound(before):raise OrgError('TASK_CHANGED',409)

    def budget(self,token,room,identity,revision,operation,quote_id=None,quote_revision=None):
        if (operation not in ('confirm','refresh','cancel') or any(type(x) is not str or not re.fullmatch('[a-f0-9]{32}',x) for x in (identity,revision))):
            raise OrgError('INVALID_REQUEST')
        c=self.c;approved=[quote_id,quote_revision]
        with c.engine.begin() as conn:
            c.lock(conn,room,room)
            row=conn.execute(select(turns).where(*c.where(turns,room,room),turns.c.id==identity)).mappings().first()
            if not row:raise OrgError('TASK_CHANGED',409)
            document=c.open(row)
            if row['model_revision']!='natural-tasks-v1' or not document.get('budget_checkpoint'):raise OrgError('TASK_CHANGED',409)
            if operation=='confirm' and document.get('budget_approval')==approved:
                self.budget_guard(conn,token,room,row,document,False)
                return self.service.read(token,room,room)
            self.budget_guard(conn,token,room,row,document)
            if row['status']!='budget_paused' or document.get('budget_revision')!=revision or not document.get('budget_quote'):
                raise OrgError('TASK_CHANGED',409)
            budget=document['budget_quote']
            if operation=='confirm' and approved!=[budget['quote']['id'],budget['quote']['revision']]:raise OrgError('TASK_CHANGED',409)
            if operation=='cancel':
                document['budget_quote']=None;document['budget_cancelled']=True;status='discarded'
            else:
                value=c.agent_budget(token,budget['generation'],operation,quote_id,quote_revision)
                self.budget_guard(conn,token,room,row,document)
                if operation=='confirm':
                    if not value['confirmed']:raise OrgError('TASK_CHANGED',409)
                    document.update(budget_quote=None,budget_approval=approved,budget_resume_at=int(c.clock()))
                    status='running'
                else:
                    if value['quote'] is not None:document['budget_quote']=dict(generation=budget['generation'],quote=value['quote'])
                    document['budget_revision']=uuid.uuid4().hex;status='budget_paused'
            conn.execute(update(turns).where(*c.where(turns,room,room),turns.c.id==identity).values(status=status,document=c.seal(row,document)))
        if operation!='confirm':return self.service.read(token,room,room)
        checkpoint=dict(document['budget_checkpoint'],document=document)
        # A committed running marker makes duplicate confirmation read-only.
        # The personal checkpoint independently claims the same unsent request once.
        return self.complete(token,room,room,checkpoint)
