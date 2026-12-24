# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in channel participation. Matrix state is authoritative, never a chat command."""
import hashlib
import json
import time

STATE = 'co.guduu.personal.ai_participation.v1'
INTERVAL = 120
HOURLY = 6
DAILY = 20


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS personal_channel_auto_attempts (
        actor TEXT NOT NULL, room TEXT NOT NULL, event TEXT NOT NULL,
        created REAL NOT NULL, PRIMARY KEY(actor,room,event))''')


def policy(events, owner, robot):
    def state(kind, key=''):
        rows=[e for e in events if e.get('type')==kind and e.get('state_key')==key]
        return rows[0] if len(rows)==1 else {}
    create=state('m.room.create');setting=state(STATE);body=setting.get('content',{})
    powers=state('m.room.power_levels').get('content',{})
    own=powers.get('users',{}).get(owner,powers.get('users_default',0))
    required=max(50,powers.get('events',{}).get(STATE,powers.get('state_default',50)),powers.get('events',{}).get('m.room.power_levels',powers.get('state_default',50)))
    if (create.get('sender')!=owner or create.get('content',{}).get('co.guduu.kind')!='personal'
        or setting.get('sender')!=owner or body.get('version')!=1 or body.get('enabled') is not True
        or type(own)!=int or own<required or not setting.get('event_id')
        or type(setting.get('origin_server_ts')) not in (int,float)):
        return None
    members=[(e.get('state_key'),e.get('event_id')) for e in events if e.get('type')=='m.room.member' and e.get('content',{}).get('membership')=='join']
    if owner not in {m[0] for m in members} or robot not in {m[0] for m in members} or any(not m[1] for m in members):return None
    scope={'setting':setting['event_id'],'members':sorted(members),'powers':state('m.room.power_levels').get('event_id'),'task':state('co.guduu.personal.task'),'topic':state('m.room.topic')}
    return {'scope':hashlib.sha256(json.dumps(scope,sort_keys=True).encode()).hexdigest(),'since':setting['origin_server_ts']}


def eligible(event, selected):
    content=event.get('content',{});stamp=event.get('origin_server_ts')
    return bool(selected and event.get('type')=='m.room.message' and content.get('msgtype')=='m.text'
        and type(content.get('body'))==str and 0<len(content['body'])<=4000
        and not content.get('m.mentions',{}).get('user_ids') and not content.get('m.mentions',{}).get('room')
        and content.get('m.relates_to',{}).get('rel_type')!='m.replace' and not event.get('unsigned',{}).get('redacted_because')
        and type(stamp) in (int,float) and selected['since']<=stamp and 0<=time.time()*1000-stamp<=120000)


def reserve(c,actor,room,event):
    now=time.time()
    if c.execute('SELECT 1 FROM personal_channel_auto_attempts WHERE actor=? AND room=? AND event=?',(actor,room,event)).fetchone():return False
    if c.execute('SELECT 1 FROM personal_channel_auto_attempts WHERE actor=? AND room=? AND created>?',(actor,room,now-INTERVAL)).fetchone():return False
    if c.execute('SELECT count(*) FROM personal_channel_auto_attempts WHERE actor=? AND room=? AND created>?',(actor,room,now-3600)).fetchone()[0]>=HOURLY:return False
    if c.execute('SELECT count(*) FROM personal_channel_auto_attempts WHERE actor=? AND created>=?',(actor,now-now%86400)).fetchone()[0]>=DAILY:return False
    c.execute('INSERT INTO personal_channel_auto_attempts VALUES (?,?,?,?)',(actor,room,event,now))
    return True


def reply(raw):
    value=json.loads(raw)
    if type(value)!=dict or set(value)!={'reply'}:raise ValueError('INVALID_AUTO_REPLY')
    answer=value['reply']
    if answer is None:return None
    if type(answer)!=str or not answer.strip() or len(answer)>4000:raise ValueError('INVALID_AUTO_REPLY')
    return answer.strip()


def authorized(app,actor,events,owner,robot):
    from guduu_personal.channel import cooperation
    from guduu_personal.goals import task_lifecycle
    selected=policy(events,owner,robot)
    if not selected:return None
    task=cooperation.room_task(events)
    if task:
        lifecycle=task_lifecycle.read(app,actor,task['task_id'])
        if lifecycle['state']!='active' or selected['since']<=lifecycle['auto_after']*1000:return None
        selected['lifecycle_revision']=lifecycle['revision']
    return selected
