# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in sandbox conversation with sealed, per-step recovery."""
import hashlib
import json
import re
import time
import subprocess
from urllib.parse import quote
from . import enabled, simulate

INTENTS={'\u786e\u8ba4\u8ba1划': 'approve', '確認計劃':'approve','\u786e\u8ba4\u6267行': 'approve', '確認執行':'approve','查看\u8fdb度': 'status', '查看進度':'status','查\u8be2\u8fdb度': 'status', '查詢進度':'status',
         '\u7ee7\u7eed任\u52a1': 'resume', '繼續任務':'resume','\u7ee7\u7eed\u6267行': 'resume', '繼續執行':'resume','\u786e\u8ba4重\u8bd5': 'retry', '確認重試':'retry','查看成果':'result','取消任\u52a1': 'cancel', '取消任務':'cancel'}
TOOLS=[('[\u90ae郵]件|[\u90ae郵]箱|gmail','gmail.read','讀取模擬郵件',{}),
       ('文[\u6863檔]|文件[\u8d44資]料|notion','notion.search','查找模擬文檔',{'query':'極光項目'}),
       ('文件[\u5939夾]|[\u7f51網][\u76d8盤]|dropbox','dropbox.list','列出模擬文件夾',{'path':''})]
HELP='請發送“模擬任務 幫我查郵件，再找相關文檔”。僅支持模擬郵件、Notion 文檔、Dropbox 文件夾的只讀查詢。'
COMMAND=re.compile(r'('+'|'.join(INTENTS)+r')\s*#?([a-f0-9]{12})[。！!]?$',re.I)


def recognizes(event):
    content=event.get('content') or {}
    if not isinstance(content,dict):
        return False
    text=content.get('body')
    return (event.get('type')=='m.room.message' and content.get('msgtype')=='m.text'
            and isinstance(text,str) and (text.strip().startswith('模擬任務') or COMMAND.fullmatch(text.strip())))


def plan_for(text):
    if not 1<=len(text)<=160 or re.search(r'[\u53d1發]送|[\u53d1發][\u7ed9給]|[\u53d1發]出|[\u8f6c轉][\u53d1發]|[\u5199寫]入|[\u7f16編][\u8f91輯]|[\u5220刪]除|付款|充值|下[\u5355單]|上[\u4f20傳]|下[\u8f7d載]|不要|[\u522b別]查|不查|[\u6267執]行命令|密[\u7801碼]|令牌|https?://|@',text,re.I):
        return None
    found=[]
    for pattern,name,label,args in TOOLS:
        match=re.search(pattern,text,re.I)
        if match:
            found.append((match.start(),name,label,args))
    steps=[]
    for _,name,label,args in sorted(found):
        op=dict(name=name,arguments=dict(args),acceptance='read_ready')
        if name=='notion.search' and steps and steps[-1]['operation']['name']=='gmail.read':
            op.update(arguments={'query':''},inputs={'query':{'dependency':0,'path':['items',0,'subject']}})
            label='按模擬郵件主題查找文檔'
        steps.append(dict(title=label,criteria='取得可驗證的模擬讀取回執',owner='ai',
                          depends_on=[len(steps)-1] if steps else [],operation=op))
    if steps:
        return dict(title=text,completion_criteria='逐步核驗所有模擬讀取結果',steps=steps)


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def describe(task,key):
    state=task['state']
    steps=task['plan']['steps']
    n=task['done']
    label=f'【模擬任務 #{key}】已核驗 {n}/{len(steps)} 步。'
    if state=='draft':
        return label+'\n'+'\n'.join(f"{i+1}. {s['title']}" for i,s in enumerate(steps))+f'\n只使用極光項目樣例，不訪問真實帳號。回覆“確認計劃 {key}”或“取消任務 {key}”。'
    if state=='complete':
        return label+'\n'+'\n'.join(s['title']+' → '+item for s,item in zip(steps,task['results']))+f'\n可回覆“查看成果 {key}”。'
    if state=='cancelled':
        return label+'任務已取消。'
    if state=='running':
        if time.time()<task['lease']:
            return label+f'正在執行。回覆“查看進度 {key}”。'
        return label+f'第 {n+1} 步結果未確認。回覆“確認重試 {key}”可重新模擬這一步。'
    return label+f'回覆“繼續任務 {key}”從第 {n+1} 步繼續。'


def handle(app,http,actor,owner,robot,room,event,scope,recheck):
    if (not enabled(actor) or event.get('sender')!=owner or 'state_key' in event or
            event.get('room_id')!=room or event['content'].get('m.relates_to',{}).get('rel_type')=='m.replace'):
        return
    text=event['content']['body'].strip()
    source=event['event_id']
    namespace=digest([actor,owner,robot,room,scope])
    token=digest([actor,room,source])
    command=COMMAND.fullmatch(text.removeprefix('模擬任務').strip(' ：:'))
    action,key=(INTENTS[command[1]],command[2].lower()) if command else ('create',token[:12])
    task_id=digest([namespace,key])
    seal_key='channel-task:'+task_id
    path=app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')
    def allowed(c):
        row=c.execute('SELECT document FROM personal_channel_bindings WHERE actor=? AND room=?',(actor,room)).fetchone()
        if not row or not enabled(actor) or not app.account(c,actor).get('enabled'):
            raise ValueError('ACCESS_CHANGED')
        binding=app.unseal(actor,'channel:'+room,row['document'])
        if binding.get('state')!='joined' or binding.get('user_id')!=robot or binding.get('owner')!=owner:
            raise ValueError('ACCESS_CHANGED')
    def load(c):
        allowed(c)
        row=c.execute('SELECT document FROM personal_channel_chat_goals WHERE actor=? AND id=?',(actor,task_id)).fetchone()
        return app.unseal(actor,seal_key,row['document']) if row else None
    def save(c,task):
        c.execute('INSERT OR REPLACE INTO personal_channel_chat_goals VALUES(?,?,?)',
                  (actor,task_id,app.seal(actor,seal_key,task)))
    def verify(task):
        recheck()
        if task:
            for ref,expected in task['refs'].items():
                if ref==source:
                    continue
                response=http.get(path+'/event/'+quote(ref,safe=''),timeout=4)
                response.raise_for_status()
                saved=response.json()
                if (saved.get('event_id')!=ref or saved.get('sender')!=owner or saved.get('room_id')!=room
                        or saved.get('type')!='m.room.message' or digest(saved.get('content'))!=expected):
                    raise ValueError('SOURCE_CHANGED')
    with app.database() as c:
        allowed(c)
        c.execute('CREATE TABLE IF NOT EXISTS personal_channel_chat_goals(actor TEXT,id TEXT,document TEXT,PRIMARY KEY(actor,id))')
        c.execute('CREATE TABLE IF NOT EXISTS personal_channel_chat_events(actor TEXT,id TEXT,created REAL,state TEXT,PRIMARY KEY(actor,id))')
        if c.execute('SELECT 1 FROM personal_channel_chat_events WHERE actor=? AND id=?',(actor,token)).fetchone():
            return
        if c.execute('SELECT count(*) FROM personal_channel_chat_events WHERE actor=? AND created>?',(actor,time.time()-60)).fetchone()[0]>=20:
            return
        c.execute('INSERT INTO personal_channel_chat_events VALUES(?,?,?,?)',(actor,token,time.time(),'received'))
        initial=load(c)
    verify(initial)
    message=None
    execute=False
    with app.database() as c:
        task=load(c)
        if task!=initial:
            return
        if action=='create':
            plan=plan_for(text[len('模擬任務'):].strip(' ：:'))
            if not plan or task:
                message=HELP
            else:
                task=dict(plan=plan,state='draft',created=time.time(),refs={source:digest(event['content'])},
                          checkpoint=None,done=0,attempts=[])
                save(c,task)
        elif not task:
            message='當前私聊找不到該模擬任務。'+HELP
        elif action=='cancel' and task['state'] not in ('complete','cancelled'):
            task.update(state='cancelled',checkpoint=None)
            save(c,task)
        elif action=='approve' and task['state']=='draft':
            if time.time()-task['created']>1800:
                message='計劃已過期，請重新提出模擬任務。'
            else:
                task['refs'][source]=digest(event['content'])
                execute=True
        elif action=='resume' and task['state']=='ready':
            execute=True
        elif action=='retry' and task['state']=='running' and time.time()>=task['lease']:
            if len(task['attempts'])>=len(task['plan']['steps'])+3:
                message='已達重試次數上限，請重新提出模擬任務。'
            else:
                execute=True
        if execute:
            task.update(state='ready',request=token)
            save(c,task)
    while execute:
        verify(task)
        with app.database() as c:
            if load(c)!=task:
                return
            task.update(state='running',lease=time.time()+35)
            task['attempts'].append(dict(event=token,step=task['done'],at=time.time()))
            save(c,task)
        outcome="verification_failed"
        try:
            result=simulate(dict(plan=task['plan'],checkpoint=task['checkpoint']),advance=True)
        except (OSError,ValueError,TimeoutError, subprocess.SubprocessError) as exc:
            outcome=type(exc).__name__
            result={}
        verify(task)
        with app.database() as c:
            if load(c)!=task:
                return
            index=task['done']
            total=len(task['plan']['steps'])
            ok=result.get('operations')==[task['plan']['steps'][index]['operation']['name']]
            if ok and index+1<total and result.get('checkpoint',{}).get('done')==index+1:
                task.update(state='ready',done=index+1,checkpoint=result['checkpoint'])
            elif (ok and index+1==total and result.get('verified') is True and
                  len(result.get('results',[]))==total and len(result.get('evidence',{}).get('steps',[]))==total):
                task.update(state='complete',done=total,checkpoint=None,evidence=result['evidence'],results=result['results'])
            else:
                task['attempts'][-1]['failure']=outcome
                task['lease']=0
            save(c,task)
            execute=task['state']=='ready'
    verify(task)
    with app.database() as c:
        if load(c)!=task:
            return
        c.execute("UPDATE personal_channel_chat_events SET state='unconfirmed' WHERE actor=? AND id=?",(actor,token))
    body=message or describe(task,key)
    with app.database() as c:
        if load(c)!=task:
            return
        response=http.put(path+'/send/m.room.message/simulation-'+token,
            json={'msgtype':'m.notice','body':body,'m.mentions':{'user_ids':[]},
                  'm.relates_to':{'m.in_reply_to':{'event_id':source}}},timeout=5)
        response.raise_for_status()
        if not str(response.json().get('event_id','')).startswith('$'):
            raise ValueError('DELIVERY_UNKNOWN')
        c.execute("UPDATE personal_channel_chat_events SET state='sent' WHERE actor=? AND id=?",(actor,token))
    return 'simulation_reply'
