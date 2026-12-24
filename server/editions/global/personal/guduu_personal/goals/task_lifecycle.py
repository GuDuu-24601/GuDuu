# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-directed task lifecycle, separate from execution success and room deletion."""
import re
import time
from urllib.parse import quote

STATES = ('active', 'ended', 'archived')


def install(c):
    c.execute("""CREATE TABLE IF NOT EXISTS personal_task_execution_control (
        actor TEXT NOT NULL, task TEXT NOT NULL, revision INTEGER NOT NULL,
        stopped_at REAL NOT NULL, PRIMARY KEY(actor,task))""")
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_lifecycle (
        actor TEXT NOT NULL, task TEXT NOT NULL, state TEXT NOT NULL,
        revision INTEGER NOT NULL, changed REAL NOT NULL, auto_after REAL NOT NULL,
        event TEXT NOT NULL, PRIMARY KEY(actor,task))''')
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_lifecycle_events (
        actor TEXT NOT NULL, task TEXT NOT NULL, event TEXT NOT NULL,
        document TEXT NOT NULL, PRIMARY KEY(actor,task,event))''')


def execution_control(c, actor, task):
    row = c.execute('SELECT revision, stopped_at FROM personal_task_execution_control WHERE actor=? AND task=?', (actor, task)).fetchone()
    return dict(row) if row else {'revision': 0, 'stopped_at': 0}


def current(c,actor,task):
    row=c.execute('SELECT state,revision,changed,auto_after,event FROM personal_task_lifecycle WHERE actor=? AND task=?',(actor,task)).fetchone()
    return dict(row) if row else {'state':'active','revision':0,'changed':0,'auto_after':0,'event':''}


def read(app,actor,task):
    with app.database() as c:
        install(c)
        return current(c,actor,task)


def command(text,events,robot):
    value=text.strip()
    mention=re.match(r'^\[@(?:\\.|[^\]])+\]\(https://matrix\.to/#/([^\s)]+)\)\s*',value)
    if mention:
        from urllib.parse import unquote
        if unquote(mention[1])!=robot:return None
        value=value[mention.end():].strip()
    name=next((e.get('content',{}).get('displayname','') for e in events if e.get('type')=='m.room.member' and e.get('state_key')==robot),'')
    for prefix in [robot]+(['@'+name,name] if name else []):
        if prefix and value.startswith(prefix):value=value[len(prefix):].lstrip(' :：,，')
    value=value.rstrip('。.!！').strip()
    patterns={'stop':r'停止(?:本次\u6267行|本次執行)', 'ended':r'(?:\u7ed3束|結束)(?:\u8fd9\u4e2a任\u52a1|這個任務|本任\u52a1|本任務)',
              'archived':r'(?:\u5f52\u6863|歸檔)(?:\u8fd9\u4e2a任\u52a1|這個任務|本任\u52a1|本任務)',
              'active':r'(?:恢\u590d|恢復)(?:\u8fd9\u4e2a任\u52a1|這個任務|本任\u52a1|本任務)'}
    return next((state for state,pattern in patterns.items() if re.fullmatch(r'(?:\u8bf7|請)?'+pattern,value)),None)


def apply(app,c,actor,task,event,target):
    """Commit receipt and stop/restore memory in the same transaction."""
    from guduu_personal.memory import task_memory
    if target not in (*STATES, 'stop'):raise ValueError('INVALID_TASK_STATE')
    install(c);task_memory.install(c)
    if c.execute('SELECT 1 FROM personal_task_lifecycle_events WHERE actor=? AND task=? AND event=?',(actor,task,event)).fetchone():return None
    prior=current(c,actor,task);now=time.time()
    if target == 'archived' and prior['state'] not in {'ended', 'archived'}:
        raise ValueError('END_TASK_BEFORE_ARCHIVE')
    receipt=app.seal(actor,'task-lifecycle:'+task+':'+event,{'before':prior['state'],'action':target,'at':now})
    inserted=c.execute('INSERT OR IGNORE INTO personal_task_lifecycle_events VALUES (?,?,?,?)',(actor,task,event,receipt))
    if not inserted.rowcount:return None
    if target in {'stop', 'ended', 'archived'}:
        c.execute('INSERT INTO personal_task_execution_control VALUES (?,?,1,?) ON CONFLICT(actor,task) DO UPDATE SET revision=revision+1,stopped_at=excluded.stopped_at', (actor,task,now))
    if target == 'stop':
        return prior
    # Repeating the same state is a no-op, never resets pause or consumes new history.
    if prior['state']!=target:
        state={'state':target,'revision':prior['revision']+1,'changed':now,'auto_after':now,'event':event}
        c.execute('INSERT OR REPLACE INTO personal_task_lifecycle VALUES (?,?,?,?,?,?,?)',(actor,task,target,state['revision'],now,now,event))
        memory=task_memory.current(c,app,actor,task)
        if memory.get('summary'):
            c.execute('INSERT OR IGNORE INTO personal_task_memory_versions VALUES (?,?,?,?)',(actor,task,memory['revision'],app.seal(actor,'task-memory-version:'+task+':'+str(memory['revision']),{'scope':memory['scope'],**memory['summary']})))
        cursor=c.execute('SELECT coalesce(max(seq),0) FROM personal_task_memory_events WHERE actor=? AND task=?',(actor,task)).fetchone()[0]
        memory.update(enabled=False,summary=None,status='paused' if target=='active' else target,revision=memory['revision']+1,cursor=cursor)
        task_memory.save(c,app,actor,task,memory)
    else:state=prior
    c.execute('UPDATE personal_task_lifecycle_events SET document=? WHERE actor=? AND task=? AND event=?',(app.seal(actor,'task-lifecycle:'+task+':'+event,{'before':prior['state'],'after':state['state'],'revision':state['revision'],'at':now}),actor,task,event))
    return state


def handle(app,http,actor,owner,robot,room,incoming,*,notify=True):
    from guduu_personal.memory import task_memory
    from guduu_personal.channel.channel_dialogue import request_id
    if incoming.get('type')!='m.room.message' or incoming.get('sender')!=owner:return False
    content=incoming.get('content',{})
    if content.get('msgtype')!='m.text' or type(content.get('body'))!=str:return False
    # Cheap exact-command gate before fetching task state. Quoted/hypothetical commands do nothing.
    if not re.search(r'(?:(?:\u7ed3束|結束|\u5f52\u6863|歸檔|恢\u590d|恢復)(?:\u8fd9\u4e2a任\u52a1|這個任務|本任\u52a1|本任務)|停止(?:本次\u6267行|本次執行))[。.!！]?$',content['body'].strip()):return False
    ctx=task_memory.context(app,http,actor,owner,robot,room,allow_inactive=True)
    if not ctx:return False
    target=command(content['body'],ctx['events'],robot)
    if not target:return False
    event=incoming.get('event_id')
    if type(event)!=str or not event.startswith('$'):return True
    source=task_memory.canonical(app,http,room,event)
    if source['sender']!=owner or command(source['text'],ctx['events'],robot)!=target:return True
    age=time.time()*1000-source['timestamp']
    if age<0 or (target=='active' and age>120000):return True
    latest=task_memory.context(app,http,actor,owner,robot,room,allow_inactive=True)
    if not latest or latest['task']['task_id']!=ctx['task']['task_id']:return True
    unchanged=latest['lifecycle']['state']==target
    task=ctx['task']['task_id']
    try:
        with app.database() as c:result=apply(app,c,actor,task,event,target)
    except ValueError as error:
        if str(error)!='END_TASK_BEFORE_ARCHIVE' or not notify:raise
        http.put(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/send/m.room.message/'+request_id(room,event)+'-lifecycle',json={'msgtype':'m.notice','body':'請先結束這個任務，再歸檔。當前任務沒有歸檔。','m.mentions':{'user_ids':[]}},timeout=5).raise_for_status()
        return True
    if not result:return True
    if target in ('stop','ended','archived'):
        from guduu_personal.terminal import cloud_coding
        cloud_coding.stop_room(app,actor,room)
    if not notify:return True
    messages={'stop':'已記錄停止本次執行的請求。已發出的模型請求可能仍在處理，停止結果請查看執行進度；已有成果保留。任務頻道繼續保留。', 'ended':'任務已結束。自動摘要和自動發言已停止，並已記錄停止執行的請求；停止結果請查看執行進度。頻道與已有成果保留，這不表示任務成功完成。',
              'archived':'任務已歸檔，可在任務總覽的“已歸檔”中查看。自動摘要和自動發言已停止；頻道與消息保留。',
              'active':'任務已恢復展示，可繼續討論。自動摘要和自動發言保持關閉；舊計劃不會自動繼續，需要執行時請提出新計劃。'}
    if unchanged and target != 'stop':
        messages[target]={'active':'任務已經處於當前任務中，本次沒有改變自動摘要或自動發言設置。','ended':'任務已經結束，自動摘要和自動發言保持停止；記錄保留。','archived':'任務已經歸檔，自動摘要和自動發言保持停止；記錄保留。'}[target]
    try:
        latest=task_memory.context(app,http,actor,owner,robot,room,allow_inactive=True)
        if not latest or latest['lifecycle']!=result:return True
        http.put(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/send/m.room.message/'+request_id(room,event)+'-lifecycle',json={'msgtype':'m.notice','body':messages[target],'m.mentions':{'user_ids':[]},'m.relates_to':{'m.in_reply_to':{'event_id':event}}},timeout=5).raise_for_status()
    except Exception:pass  # State remains committed; no automatic message retry.
    return True


def reconcile(app,http,actor,owner,robot,room,since):
    """A serial worker must observe stop commands queued while its model was running."""
    r=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/messages',params={'dir':'b','limit':30},timeout=5);r.raise_for_status()
    events=r.json().get('chunk',[])
    if len(events)>=30 and min(e.get('origin_server_ts',since*1000) for e in events)>=since*1000:raise ValueError('TASK_ACTIVITY_WINDOW_EXCEEDED')
    for e in sorted(events,key=lambda e:e.get('origin_server_ts',0)):
        if e.get('origin_server_ts',0)>=since*1000:handle(app,http,actor,owner,robot,room,e)


def status_api(app,actor,body):
    """Read channel-visible automation state after live membership authorization."""
    from guduu_personal.privacy import privacy_http as httpx
    from guduu_personal.channel import channel_identity
    from guduu_personal.channel import cooperation
    from guduu_personal.channel import cooperation_channel
    if set(body)!={'action','revision','room'} or type(body['room'])!=str or not body['room'].startswith('!'):
        raise app.Rejected('INVALID_REQUEST')
    room=body['room']
    with httpx.Client(timeout=5,trust_env=False,follow_redirects=False,headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
        who=http.get(app.MATRIX+'/_matrix/client/v3/account/whoami');who.raise_for_status()
        owner=who.json().get('user_id','')
        if channel_identity.actor_for(app,owner)!=actor:raise app.Rejected('FORBIDDEN',403)
        events=channel_identity.guard(app,http,room,owner)
        creation=next(e for e in events if e.get('type')=='m.room.create' and e.get('state_key')=='')
        if creation.get('content',{}).get('co.guduu.kind')!='personal':raise app.Rejected('FORBIDDEN',403)
        task_owner=creation.get('sender','')
        task_actor=channel_identity.actor_for(app,task_owner)
        task=cooperation.room_task(events)
        state=None
        if task:
            with app.database() as c:
                cooperation_channel.install_records(c)
                install(c)
                row=c.execute('SELECT document FROM personal_task_records WHERE actor=? AND id=?',(task_actor,task['task_id'])).fetchone()
                if not row:raise app.Rejected('FORBIDDEN',403)
                record=app.unseal(task_actor,'task:'+task['task_id'],row['document'])
                channel=record['channel']
                if channel.get('state')!='created' or channel.get('room_id')!=room or channel.get('request')!=creation.get('content',{}).get(cooperation_channel.REQUEST):raise app.Rejected('FORBIDDEN',403)
                state=current(c,task_actor,task['task_id'])
                state={key:state[key] for key in ('state','revision','auto_after')}
                state['execution_control'] = {'version':1, **execution_control(c, task_actor, task['task_id'])}
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    from guduu_personal.goals import goal_cadence
    with app.database() as c:
        foreground_busy = goal_cadence.chat_busy(c, actor)
    return {'room':room,'task_lifecycle':state,'foreground_busy':foreground_busy}


def control_api(app, actor, body):
    from guduu_personal.privacy import privacy_http as httpx
    from guduu_personal.channel import channel_identity
    if set(body) != {'action','revision','room','event'} or type(body['event']) is not str or not body['event'].startswith('$') or len(body['event']) > 255:
        raise app.Rejected('INVALID_REQUEST')
    room = body['room']
    # Reuse live membership and task-to-channel binding verification.
    view = status_api(app, actor, {'action':'task_lifecycle_status','revision':body['revision'],'room':room})
    if view['task_lifecycle'] is None:raise app.Rejected('TASK_NOT_FOUND',409)
    with httpx.Client(timeout=5,trust_env=False,follow_redirects=False,headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
        who=http.get(app.MATRIX+'/_matrix/client/v3/account/whoami');who.raise_for_status()
        owner=who.json()['user_id']
        if channel_identity.actor_for(app,owner)!=actor:raise app.Rejected('FORBIDDEN',403)
        with app.database() as c:
            row=c.execute('SELECT document FROM personal_channel_bindings WHERE actor=? AND room=?',(actor,room)).fetchone()
            if not row:raise app.Rejected('FORBIDDEN',403)
            binding=app.unseal(actor,'channel:'+room,row['document'])
        if binding.get('owner')!=owner or binding.get('state')!='joined':raise app.Rejected('FORBIDDEN',403)
        response=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/event/'+quote(body['event'],safe=''));response.raise_for_status()
        incoming=response.json()
        if incoming.get('event_id')!=body['event'] or incoming.get('sender')!=owner:raise app.Rejected('FORBIDDEN',403)
        if not 0 <= time.time()*1000-incoming.get('origin_server_ts',0) <= 120000:raise app.Rejected('TASK_CHANGED',409)
        try:
            handled=handle(app,http,actor,owner,binding['user_id'],room,incoming,notify=False)
        except ValueError as error:
            if str(error)=='END_TASK_BEFORE_ARCHIVE':raise app.Rejected('END_TASK_BEFORE_ARCHIVE',409) from None
            raise
        if not handled:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        receipt=c.execute('SELECT 1 FROM personal_task_lifecycle_events WHERE actor=? AND event=?',(actor,body['event'])).fetchone()
        if not receipt:raise app.Rejected('TASK_CHANGED',409)
    return status_api(app,actor,{'action':'task_lifecycle_status','revision':body['revision'],'room':room})
