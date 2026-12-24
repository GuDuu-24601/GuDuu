# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded task-only memory upkeep. No private history, tools or proactive posting."""
from guduu_personal.accounts import dispatch_policy
import asyncio
import hashlib
import json
import re
import time
from urllib.parse import quote

from guduu_personal.channel import cooperation
from guduu_personal.goals import task_lifecycle
from guduu_personal.channel.channel_request import model_request_id
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.channel.channel_identity import guard, registry

BATCH = 6
QUIET_SECONDS = 120
MIN_INTERVAL = 300
DAILY_CALLS = 12
MAX_SOURCES = 40
MAX_NEW = 12
MAX_ITEMS = 16


# Text that looks like a credential never becomes model input.
SECRET = re.compile(r'(?i)(password|api.?key|access.?token|secret|密[\u7801碼\u94a5鑰]|\u9a8c\u8bc1\u7801|驗證碼|sk-[a-z0-9]|\b\d{12,}\b)')

def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_memory (
        actor TEXT NOT NULL, task TEXT NOT NULL, document TEXT NOT NULL,
        PRIMARY KEY(actor,task))''')
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_memory_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, task TEXT NOT NULL,
        scope TEXT NOT NULL, event TEXT NOT NULL, document TEXT NOT NULL,
        created REAL NOT NULL, UNIQUE(actor,task,event))''')
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_memory_attempts (
        actor TEXT NOT NULL, task TEXT NOT NULL, batch TEXT NOT NULL,
        created REAL NOT NULL, state TEXT NOT NULL, PRIMARY KEY(actor,task,batch))''')
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_memory_versions (
        actor TEXT NOT NULL, task TEXT NOT NULL, revision INTEGER NOT NULL,
        document TEXT NOT NULL, PRIMARY KEY(actor,task,revision))''')
    c.execute('CREATE INDEX IF NOT EXISTS task_memory_queue ON personal_task_memory_events(actor,task,scope,seq)')


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def context(app, http, actor, owner, robot, room, allow_inactive=False):
    with app.database() as c:
        row=c.execute('SELECT document FROM personal_channel_bindings WHERE actor=? AND room=?',(actor,room)).fetchone()
        if not row:return None
        binding=app.unseal(actor,'channel:'+room,row['document'])
        if binding.get('state')!='joined' or binding.get('user_id')!=robot or binding.get('owner')!=owner:return None
        if not allow_inactive and not app.account(c,actor).get('enabled'):return None
    events = guard(app,http,room,owner,robot)
    task = cooperation.room_task(events)
    if not task:
        return None
    # A summary can only be shared with the identical membership epoch.
    audience = sorted((e.get('state_key'),e.get('event_id')) for e in events
                      if e.get('type')=='m.room.member' and e.get('content',{}).get('membership')=='join')
    if not audience or any(not event for _,event in audience):
        return None
    with app.database() as c:
        row=c.execute('SELECT document FROM personal_task_records WHERE actor=? AND id=?',(actor,task['task_id'])).fetchone()
        if not row:return None
        record=app.unseal(actor,'task:'+task['task_id'],row['document'])
    if record['channel'].get('room_id') != room or record['channel']['state']!='created':return None
    creation=next(e for e in events if e.get('type')=='m.room.create' and e.get('state_key')=='')
    if creation.get('sender')!=owner or creation.get('content',{}).get('co.guduu.personal.channel.request')!=record['channel']['request']:return None
    lifecycle=task_lifecycle.read(app,actor,task['task_id'])
    if not allow_inactive and lifecycle['state']!='active':return None
    return {'lifecycle':lifecycle,'task':task,'scope':digest({'task':task,'audience':audience,'lifecycle_revision':lifecycle['revision']}),'members':{u for u,_ in audience},'events':events}


def current(c,app,actor,task):
    row=c.execute('SELECT document FROM personal_task_memory WHERE actor=? AND task=?',(actor,task)).fetchone()
    return app.unseal(actor,'task-memory:'+task,row['document']) if row else {'enabled':True,'revision':0,'cursor':0,'scope':None,'summary':None,'status':'collecting','updated':0,'last_attempt':0}


def save(c,app,actor,task,state):
    c.execute('INSERT OR REPLACE INTO personal_task_memory VALUES (?,?,?)',
              (actor,task,app.seal(actor,'task-memory:'+task,state)))


def canonical(app,http,room,event_id):
    r=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/event/'+quote(event_id,safe=''),timeout=3)
    r.raise_for_status();e=r.json();content=e.get('content',{})
    if e.get('event_id')!=event_id or e.get('type')!='m.room.message' or content.get('msgtype')!='m.text':raise ValueError('SOURCE_UNAVAILABLE')
    if e.get('unsigned',{}).get('redacted_because') or content.get('m.relates_to',{}).get('rel_type')=='m.replace':raise ValueError('SOURCE_CHANGED')
    text=content.get('body')
    if type(text)!=str or not text.strip() or len(text)>4000:raise ValueError('SOURCE_LIMIT')
    if SECRET.search(text):raise ValueError('SOURCE_SECRET')
    if type(e.get('origin_server_ts')) not in (int,float):raise ValueError('SOURCE_TIME')
    return {'event':event_id,'sender':e['sender'],'text':text,'timestamp':e.get('origin_server_ts'), 'digest':digest({'sender':e['sender'],'text':text})}


def command(text,owner, sender,events,robot):
    if sender!=owner:return None
    name=next((e.get('content',{}).get('displayname','') for e in events if e.get('type')=='m.room.member' and e.get('state_key')==robot),'')
    value=text.strip()
    for prefix in [robot, '@'+name, name]:
        if prefix and value.startswith(prefix):value=value[len(prefix):].lstrip(' :：,，')
    value=value.rstrip('。.!！').strip()
    if re.fullmatch(r'(?:\u8bf7|請)?(?:\u6682停|暫停|停止)(?:\u8fd9\u4e2a任\u52a1的|這個任務的|本任\u52a1的|本任務的|任\u52a1|任務)(?:\u8bb0\u5fc6整理|記憶整理|摘要整理|自\u52a8整理|自動整理)',value):return 'pause'
    if re.fullmatch(r'(?:\u8bf7|請)?(?:恢\u590d|恢復|\u7ee7\u7eed|繼續)(?:\u8fd9\u4e2a任\u52a1的|這個任務的|本任\u52a1的|本任務的|任\u52a1|任務)(?:\u8bb0\u5fc6整理|記憶整理|摘要整理|自\u52a8整理|自動整理)',value):return 'resume'
    return None


def capture(app,http,actor,owner,robot,room,incoming):
    ctx=context(app,http,actor,owner,robot,room)
    if not ctx:return
    task=ctx['task']['task_id'];event=incoming.get('event_id')
    if type(event)!=str or not event.startswith('$'):return
    content=incoming.get('content',{})
    # Invalidate an edited/redacted source; never resurrect its stored excerpt.
    target=None
    if incoming.get('type')=='m.room.redaction':
        target=incoming.get('redacts') or content.get('redacts')
    elif content.get('m.relates_to',{}).get('rel_type')=='m.replace':
        target=content['m.relates_to'].get('event_id')
    if target:
        with app.database() as c:
            c.execute('DELETE FROM personal_task_memory_events WHERE actor=? AND task=? AND event=?',(actor,task,target))
            state=current(c,app,actor,task);state.update(summary=None,status='source_changed',revision=state['revision']+1)
            save(c,app,actor,task,state)
        return
    if incoming.get('type')!='m.room.message' or content.get('msgtype')!='m.text':return
    if incoming.get('sender') in {r.get('user_id') for r in registry()}:return
    try:source=canonical(app,http,room,event)
    except (ValueError,KeyError,httpx.HTTPError):
        with app.database() as c:
            state=current(c,app,actor,task);state.update(summary=None,status='source_unavailable',revision=state['revision']+1);save(c,app,actor,task,state)
        return
    if source['sender'] not in ctx['members'] or source['sender'] in {r.get('user_id') for r in registry()}:return
    stamp=source['timestamp']
    if type(stamp) not in (int,float) or not 0<=time.time()*1000-stamp<=120000:return
    if stamp<=ctx['lifecycle']['changed']*1000:return
    action=command(source['text'],owner,source['sender'],ctx['events'],robot)
    with app.database() as c:
        state=current(c,app,actor,task)
        if action:
            state.update(enabled=action=='resume',summary=None,status='paused' if action=='pause' else 'collecting',revision=state['revision']+1)
            state['cursor']=c.execute('SELECT coalesce(max(seq),0) FROM personal_task_memory_events WHERE actor=? AND task=?',(actor,task)).fetchone()[0]
            save(c,app,actor,task,state);return
        if not state['enabled']:return
        if state['scope']!=ctx['scope']:
            state.update(scope=ctx['scope'],summary=None,status='collecting',revision=state['revision']+1)
        meta={k:source[k] for k in ('event','sender','timestamp','digest')}
        c.execute('INSERT OR IGNORE INTO personal_task_memory_events(actor,task,scope,event,document,created) VALUES (?,?,?,?,?,?)',
                  (actor,task,ctx['scope'],event,app.seal(actor,'task-source:'+task+':'+event,meta),time.time()))
        state.update(updated=time.time());save(c,app,actor,task,state)


def validate(raw,sources):
    value=json.loads(raw)
    if type(value)!=dict or set(value)!={'items'} or type(value['items'])!=list or len(value['items'])>MAX_ITEMS:raise ValueError('INVALID_SUMMARY')
    by_id={s['event']:s for s in sources}
    for item in value['items']:
        if type(item)!=dict or set(item)!={'kind','text','sources'} or item['kind'] not in ('goal','decision','todo','blocker','uncertain','correction'):raise ValueError('INVALID_ITEM')
        if type(item['text'])!=str or not 1<=len(item['text'])<=300 or type(item['sources'])!=list or not 1<=len(item['sources'])<=3:raise ValueError('INVALID_ITEM')
        if SECRET.search(item['text']):raise ValueError('SUMMARY_SECRET')
        for ref in item['sources']:
            if type(ref)!=dict or set(ref)!={'event','quote'} or ref['event'] not in by_id or type(ref['quote'])!=str or not 1<=len(ref['quote'])<=240 or ref['quote'] not in by_id[ref['event']]['text']:raise ValueError('INVALID_EVIDENCE')
    return value


def materialize(app,http,actor,task,room,scope,ids,members):
    sources=[]
    for event in ids:
        with app.database() as c:
            row=c.execute('SELECT document FROM personal_task_memory_events WHERE actor=? AND task=? AND scope=? AND event=?',(actor,task,scope,event)).fetchone()
            if not row:raise ValueError('SOURCE_MISSING')
            meta=app.unseal(actor,'task-source:'+task+':'+event,row['document'])
        source=canonical(app,http,room,event)
        if source['digest']!=meta['digest'] or source['sender'] not in members:raise ValueError('SOURCE_CHANGED')
        sources.append(source)
    return sorted(sources,key=lambda source:(source['timestamp'],source['event']))


def upkeep(app,http,actor,owner,robot,room,summarize):
    ctx=context(app,http,actor,owner,robot,room)
    if not ctx or not dispatch_policy.permits(app, 'task_memory'):return
    task=ctx['task']['task_id'];now=time.time()
    with app.database() as c:
        state=current(c,app,actor,task)
        if not state['enabled'] or state['scope']!=ctx['scope'] or now-state['last_attempt']<MIN_INTERVAL:return
        rows=c.execute('SELECT seq,event FROM personal_task_memory_events WHERE actor=? AND task=? AND scope=? AND seq>? ORDER BY seq LIMIT ?',
                       (actor,task,ctx['scope'],state['cursor'],MAX_NEW)).fetchall()
        if not rows or len(rows)<BATCH and now-state['updated']<QUIET_SECONDS:return
        if c.execute('SELECT count(*) FROM personal_task_memory_attempts WHERE actor=? AND created>=?',(actor,now-now%86400)).fetchone()[0]>=DAILY_CALLS:return
        account=app.account(c,actor)
        if not account.get('enabled'):return
        batch=digest({'scope':ctx['scope'],'events':[r['event'] for r in rows]})
        if c.execute('SELECT 1 FROM personal_task_memory_attempts WHERE actor=? AND task=? AND batch=?',(actor,task,batch)).fetchone():return
        prior=(state.get('summary') or {}).get('source_ids',[])
        ids=list(dict.fromkeys(prior+[r['event'] for r in rows]))[-MAX_SOURCES:]
        previous_revision=(state.get('summary') or {}).get('revision')
        revision=state['revision']+1
        c.execute('INSERT INTO personal_task_memory_attempts VALUES (?,?,?,?,?)',(actor,task,batch,now,'pending'))
        state.update(cursor=rows[-1]['seq'],last_attempt=now,revision=revision,summary=None,status='updating')
        save(c,app,actor,task,state)
    try:
        sources=materialize(app,http,actor,task,room,ctx['scope'],ids,ctx['members'])
        if sum(len(v['text']) for v in sources)>24000:raise ValueError('SUMMARY_INPUT_LIMIT')
        settings=app.model_settings(actor,account,model_request_id(actor,'task-memory',task+':'+batch),task=task,purpose='task-memory',text='')
        latest=context(app,http,actor,owner,robot,room)
        if not latest or latest['scope']!=ctx['scope']:raise ValueError('SCOPE_CHANGED')
        raw=asyncio.run(summarize(settings,sources))
        task_lifecycle.reconcile(app,http,actor,owner,robot,room,now)
        result=validate(raw,sources)
        # Generation never commits after pause, membership changes or missing evidence.
        latest=context(app,http,actor,owner,robot,room)
        if not latest or latest['scope']!=ctx['scope']:raise ValueError('SCOPE_CHANGED')
        materialize(app,http,actor,task,room,ctx['scope'],ids,latest['members'])
        # The worker is serial: inspect new traffic before committing a delayed model result.
        tail=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/messages',params={'dir':'b','limit':30},timeout=3)
        tail.raise_for_status();recent=tail.json().get('chunk',[])
        if len(recent)>=30 and min(e.get('origin_server_ts',now*1000+1) for e in recent)>=now*1000:raise ValueError('NEW_ACTIVITY_LIMIT')
        for event in recent:
            if event.get('origin_server_ts',0)<now*1000:continue
            if event.get('sender')==owner and command(event.get('content',{}).get('body',''),owner,owner,latest['events'],robot)=='pause':
                with app.database() as c:
                    paused=current(c,app,actor,task);paused.update(enabled=False,summary=None,status='paused',revision=paused['revision']+1);save(c,app,actor,task,paused)
                raise ValueError('PAUSED')
            if event.get('event_id') not in ids and event.get('sender') in latest['members'] and event.get('type') in ('m.room.message','m.room.redaction'):raise ValueError('NEW_ACTIVITY')
        used=list(dict.fromkeys(ref['event'] for item in result['items'] for ref in item['sources']))
        with app.database() as c:
            saved=current(c,app,actor,task)
            if not app.account(c,actor).get('enabled') or not saved['enabled'] or saved['revision']!=revision or saved['scope']!=ctx['scope']:raise ValueError('STALE_SUMMARY')
            saved.update(status='ready',summary={'revision':revision,'items':result['items'],'source_ids':used,'generated_at':time.time(),'covers_through':rows[-1]['seq'],'previous_revision':previous_revision})
            save(c,app,actor,task,saved)
            c.execute('INSERT INTO personal_task_memory_versions VALUES (?,?,?,?)',(actor,task,revision,app.seal(actor,'task-memory-version:'+task+':'+str(revision),{'scope':ctx['scope'],**saved['summary']})))
            c.execute("UPDATE personal_task_memory_attempts SET state='succeeded' WHERE actor=? AND task=? AND batch=?",(actor,task,batch))
    except Exception:
        with app.database() as c:
            saved=current(c,app,actor,task)
            if saved['revision']==revision:saved.update(summary=None,status='unavailable');save(c,app,actor,task,saved)
            c.execute("UPDATE personal_task_memory_attempts SET state='unavailable' WHERE actor=? AND task=? AND batch=?",(actor,task,batch))
        # No charge retry, notification, or guessed summary on failure.


def recall(app,http,actor,owner,robot,room,exclude_event=None,query=""):
    ctx=context(app,http,actor,owner,robot,room)
    if not ctx:return None
    task=ctx['task']['task_id']
    with app.database() as c:
        state=current(c,app,actor,task)
        pending=c.execute('SELECT 1 FROM personal_task_memory_events WHERE actor=? AND task=? AND scope=? AND seq>? AND event!=? LIMIT 1',
                          (actor,task,ctx['scope'],(state.get('summary') or {}).get('covers_through',0),exclude_event or '')).fetchone()
    if not state['enabled']:return {'status':'paused','items':[]}
    if state['scope']!=ctx['scope'] or pending or not state.get('summary'):return {'status':'not_current','items':[]}
    try:
        evidence=materialize(app,http,actor,task,room,ctx['scope'],state['summary']['source_ids'],ctx['members'])
    except Exception:return {'status':'not_current','items':[]}
    excerpts=[]
    if re.search(r'原文|依\u636e|依據|詳情|\u8be6情|哪\u6761|哪條|source|evidence|detail',query,re.I):
        excerpts=[{'event':v['event'],'sender':v['sender'],'text':v['text'][:1600],'truncated':len(v['text'])>1600} for v in evidence[-4:]]
    return {'status':'ready','excerpts':excerpts,'coverage':'bounded_task_messages_only','revision':state['revision'],'generated_at':state['summary']['generated_at'],
            'items':state['summary']['items'],'room':room}


def due_rooms(app,actor):
    """Local queue scan first; avoid polling every channel's state while nothing changed."""
    now=time.time();due=[]
    with app.database() as c:
        if not app.account(c,actor).get('enabled'):return []
        if c.execute('SELECT count(*) FROM personal_task_memory_attempts WHERE actor=? AND created>=?',(actor,now-now%86400)).fetchone()[0]>=DAILY_CALLS:return []
        tasks=c.execute('SELECT DISTINCT task FROM personal_task_memory_events WHERE actor=?',(actor,)).fetchall()
        for row in tasks:
            task=row['task'];state=current(c,app,actor,task)
            if not state['enabled'] or not state['scope'] or now-state['last_attempt']<MIN_INTERVAL:continue
            count=c.execute('SELECT count(*) FROM personal_task_memory_events WHERE actor=? AND task=? AND scope=? AND seq>?',(actor,task,state['scope'],state['cursor'])).fetchone()[0]
            if not count or count<BATCH and now-state['updated']<QUIET_SECONDS:continue
            record=c.execute('SELECT document FROM personal_task_records WHERE actor=? AND id=?',(actor,task)).fetchone()
            if not record:continue
            doc=app.unseal(actor,'task:'+task,record['document']);room=doc['channel'].get('room_id')
            if room and doc['channel']['state']=='created':due.append((state['updated'],room))
    return [room for _,room in sorted(due)[:3]]
