# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit creation of one private personal text channel per confirmed proposal."""
import hashlib
import hmac
import re
import time
import uuid
from urllib.parse import quote
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.channel import channel_identity
from guduu_personal.channel import cooperation
from guduu_personal.goals import task_lifecycle

REQUEST = 'co.guduu.personal.channel.request'

def install_records(c):
    task_lifecycle.install(c)
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_records (
        actor TEXT NOT NULL, id TEXT NOT NULL, created REAL NOT NULL,
        document TEXT NOT NULL, PRIMARY KEY(actor,id))''')
    c.execute('CREATE INDEX IF NOT EXISTS personal_task_order ON personal_task_records(actor,created,id)')
    c.execute('''CREATE TABLE IF NOT EXISTS personal_task_migrations (
        actor TEXT PRIMARY KEY, completed REAL NOT NULL)''')


def record_task(app, c, actor, turn, thread, created, plan, insert_only=False):
    """Persist only explicitly requested task metadata, never the source conversation."""
    if plan.get('kind') != 'task_channel' or not plan.get('channel_creation'):
        return
    task = cooperation.task_content(plan)
    identifier = task['task_id']
    channel = plan['channel_creation']
    if channel.get('state') not in ('pending', 'unknown', 'created') or not re.fullmatch(r'[a-f0-9]{32}', channel.get('request', '')):
        raise ValueError('INVALID_TASK_RECORD')
    room = channel.get('room_id')
    if channel['state'] == 'created' and (type(room) != str or not room.startswith('!') or len(room) > 512):
        raise ValueError('INVALID_TASK_ROOM')
    selected = {k: channel[k] for k in ('request', 'name', 'state', 'updated', 'room_id') if k in channel}
    row = c.execute('SELECT document FROM personal_task_records WHERE actor=? AND id=?', (actor, identifier)).fetchone()
    if row:
        saved = app.unseal(actor, 'task:' + identifier, row['document'])
        if saved['source']['turn'] != turn or saved['source']['thread'] != thread or saved['channel']['request'] != selected['request']:
            raise ValueError('TASK_SOURCE_CONFLICT')
        if insert_only:
            return
        if saved['channel']['state'] == 'created':
            if selected['state'] != 'created':
                return
            if saved['channel']['room_id'] != room:
                raise ValueError('TASK_ROOM_CONFLICT')
        if saved['channel'] == selected:
            return
        saved['channel'] = selected
        saved['version'] += 1
        saved['updated'] = time.time()
        c.execute('UPDATE personal_task_records SET document=? WHERE actor=? AND id=?',
                  (app.seal(actor, 'task:' + identifier, saved), actor, identifier))
    else:
        saved = {'task_id': identifier, 'source': {'turn': turn, 'thread': thread, 'version': plan['version']},
                 'fields': task['fields'], 'channel': selected, 'version': 1,
                 'scope': 'personal_task_channel', 'created': created, 'updated': time.time()}
        c.execute('INSERT INTO personal_task_records VALUES (?,?,?,?)',
                  (actor, identifier, created, app.seal(actor, 'task:' + identifier, saved)))


def migrate_records(app, c, actor):
    """One transactional backfill from retained owner records; no channel/model calls."""
    install_records(c)
    if c.execute('SELECT 1 FROM personal_task_migrations WHERE actor=?', (actor,)).fetchone():
        return
    rows = c.execute("SELECT id,thread,created,document FROM turns WHERE actor=? AND status='succeeded' ORDER BY created,id", (actor,))
    while True:
        batch = rows.fetchmany(100)
        if not batch:
            break
        for row in batch:
            doc = app.unseal(actor, row['id'], row['document'])
            record_task(app, c, actor, row['id'], row['thread'], row['created'], doc.get('cooperation') or {}, insert_only=True)
    c.execute('INSERT INTO personal_task_migrations VALUES (?,?)', (actor, time.time()))


def observe_task(app, actor, identifier, task, name, event_id, expected_version):
    """Store a versioned description only after current channel access was checked."""
    with app.database() as c:
        row = c.execute('SELECT document FROM personal_task_records WHERE actor=? AND id=?', (actor, identifier)).fetchone()
        if not row or task['task_id'] != identifier:
            raise ValueError('TASK_RECORD_MISSING')
        saved = app.unseal(actor, 'task:' + identifier, row['document'])
        if saved['version'] != expected_version:
            return  # A newer observation or creation receipt already won.
        observed = {'fields': task['fields'], 'name': name, 'event_id': event_id}
        if saved.get('observed') == observed:
            return
        saved.update(observed=observed, version=saved['version'] + 1, updated=time.time())
        c.execute('UPDATE personal_task_records SET document=? WHERE actor=? AND id=?',
                  (app.seal(actor, 'task:' + identifier, saved), actor, identifier))


def handle(app, actor, body):
    if set(body) != {'action','revision','thread','turn','version','name'} or body['action'] not in ('cooperation_channel_create','cooperation_channel_check'):
        raise app.Rejected('INVALID_REQUEST')
    name=body['name']
    if type(name)!=str or not name.strip() or len(name)>80 or re.search(r'[\x00-\x1f\x7f]',name):raise app.Rejected('INVALID_REQUEST')
    auth=app.request.headers.get('Authorization','')
    with httpx.Client(timeout=20,trust_env=False,follow_redirects=False,headers={'Authorization':auth}) as http:
        who=http.get(app.MATRIX+'/_matrix/client/v3/account/whoami')
        if who.status_code!=200:raise app.Rejected('LOGIN_REQUIRED',401)
        user=who.json().get('user_id','')
        derived=hmac.new(app.KEY,('personal-v1:'+app.SERVER+':'+user).encode(),hashlib.sha256).hexdigest()
        if derived!=actor:raise app.Rejected('FORBIDDEN',403)
        with app.database() as c:
            migrate_records(app,c,actor)
            a=app.account(c,actor)
            if a['thread']!=body['thread'] or a['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
            if c.execute("SELECT 1 FROM turns WHERE actor=? AND status='pending'",(actor,)).fetchone():raise app.Rejected('CHANGED',409)
            proposals=[];all_proposals=[]
            for row in c.execute('SELECT * FROM turns WHERE actor=? AND thread=? ORDER BY created,id',(actor,a['thread'])):
                doc=app.unseal(actor,row['id'],row['document'])
                if row['status']=='succeeded' and (doc.get('task_discussion') or doc.get('task_discussion_closed')):proposals=[]
                if row['status']=='succeeded' and doc.get('cooperation'):
                    proposals.append((row,doc));all_proposals.append((row,doc))
            existing=next(((r,d) for r,d in all_proposals if r['id']==body['turn'] and d['cooperation'].get('kind')=='task_channel' and d['cooperation'].get('channel_creation')),None)
            if existing and body['action']=='cooperation_channel_check':proposals=[existing]
            if not proposals or proposals[-1][0]['id']!=body['turn']:raise app.Rejected('CHANGED',409)
            row,doc=proposals[-1];plan=doc['cooperation']
            if plan['version']!=body['version'] or not (plan['state']=='confirmed' or plan.get('kind')=='task_channel' and plan['state']=='draft' and body['action']=='cooperation_channel_create'):raise app.Rejected('CHANGED',409)
            channel=plan.get('channel_creation')
            if channel:
                if channel['name']!=name.strip():raise app.Rejected('CHANGED',409)
                if channel['state']=='created' and body['action']=='cooperation_channel_create':
                    record_task(app,c,actor,row['id'],row['thread'],row['created'],plan)
                    return app.snapshot(c,actor)
                if body['action']=='cooperation_channel_create':raise app.Rejected('CHANGED',409)
                if channel['state']=='pending' and time.time()-channel['updated']<60:raise app.Rejected('CHANGED',409)
            else:
                if body['action']!='cooperation_channel_create':raise app.Rejected('INVALID_REQUEST')
                if time.time()>plan.get('updated',row['created'])+86400:raise app.Rejected('CHANGED',409)
                plan['state']='confirmed'
                channel={'request':uuid.uuid4().hex,'name':name.strip(),'state':'pending','updated':time.time()}
                plan['channel_creation']=channel
                c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(app.seal(actor,row['id'],doc),actor,row['id']))
                a['revision']=uuid.uuid4().hex;app.save(c,actor,a)
            record_task(app,c,actor,row['id'],row['thread'],row['created'],plan)
            source_created=row['created']
        room=None
        try:
            if channel.get('state')=='created':
                room=channel.get('room_id')
            elif body['action']=='cooperation_channel_check':
                joined=http.get(app.MATRIX+'/_matrix/client/v3/joined_rooms');joined.raise_for_status()
                rooms=joined.json()['joined_rooms']
                if len(rooms)>300:raise ValueError('CHECK_LIMIT')
                for candidate in rooms:
                    state=http.get(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(candidate,safe='')+'/state');state.raise_for_status()
                    create=next((v for v in state.json() if v.get('type')=='m.room.create' and v.get('state_key')==''),{})
                    content=create.get('content',{})
                    if create.get('sender')==user and content.get(REQUEST)==channel['request'] and content.get('co.guduu.kind')=='personal' and not content.get('co.guduu.organization'):
                        room=candidate;break
            else:
                response=http.post(app.MATRIX+'/_matrix/client/v3/createRoom',json={
                    'name':channel['name'],'room_version':'11','preset':'private_chat',
                    'creation_content':{'m.federate':False,'co.guduu.kind':'personal','co.guduu.channel_kind':'text',REQUEST:channel['request']},
                    'power_level_content_override':{'users':{user:100},'users_default':0,'state_default':50,'events_default':0,'invite':50,'kick':50,'ban':50,'redact':50},
                    'initial_state':([{'type':cooperation.TASK_EVENT,'state_key':'','content':cooperation.task_content(plan)}] if plan.get('kind')=='task_channel' else [])+[{'type':'m.room.history_visibility','state_key':'','content':{'history_visibility':'joined'}},{'type':'m.room.guest_access','state_key':'','content':{'guest_access':'forbidden'}}]})
                response.raise_for_status();room=response.json()['room_id']
            if room is not None and (type(room)!=str or not room.startswith('!') or len(room)>512):raise ValueError('INVALID_ROOM')
        except Exception:
            room=None
        ai = None
        if room:
            # A failed AI enrollment never destroys or recreates the successful channel.
            try:
                ai = channel_identity.attach(app, actor, user, room, http, a.get('name', 'GuDuu'))
            except Exception:
                ai = {'state': 'awaiting_identity'}
        # Keep unknown requests reserved. Checking never sends a second createRoom.
        with app.database() as c:
            row=c.execute('SELECT document,created FROM turns WHERE actor=? AND thread=? AND id=?',(actor,body['thread'],body['turn'])).fetchone()
            # Losing the source conversation must not lose the external create receipt.
            # Never reconstruct a deleted turn; finish only the independent task record.
            if not row and plan.get('kind') != 'task_channel':raise app.Rejected('NOT_FOUND',404)
            doc=app.unseal(actor,body['turn'],row['document']) if row else {'cooperation':plan}
            saved=doc['cooperation']['channel_creation']
            if saved['request']!=channel['request']:raise app.Rejected('CHANGED',409)
            if doc['cooperation'].get('kind')=='task_channel':saved['task_state']='awaiting_setup'
            if ai is not None:saved['main_ai']=ai
            if saved['state']!='created':saved.update(state='created' if room else 'unknown',room_id=room,updated=time.time())
            if row:c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(app.seal(actor,body['turn'],doc),actor,body['turn']))
            record_task(app,c,actor,body['turn'],body['thread'],source_created,doc['cooperation'])
            a=app.account(c,actor);a['revision']=uuid.uuid4().hex;app.save(c,actor,a)
            return app.snapshot(c,actor)


def overview(app, actor, body):
    """Read task channels across conversations; never enroll or execute anything."""
    if not {'action','revision','cursor'} <= set(body) or set(body)-{'action','revision','cursor','filter','query'}:
        raise app.Rejected('INVALID_REQUEST')
    query=body.get('query','')
    if type(query)!=str or len(query)>120:raise app.Rejected('INVALID_REQUEST')
    query=query.strip().casefold()
    selected = body.get('filter', 'current')
    if selected not in ('current', 'archived'):raise app.Rejected('INVALID_REQUEST')
    cursor = body['cursor']
    if cursor is not None and (type(cursor) != list or len(cursor) != 2 or
            type(cursor[0]) not in (int, float) or not 0 <= cursor[0] < 1e12 or
            type(cursor[1]) != str or not re.fullmatch(r'[a-f0-9]{32}', cursor[1])):
        raise app.Rejected('INVALID_REQUEST')
    restricted = getattr(app, 'resident_chat_actor', None) == actor
    with (app.database(readonly=True) if restricted else app.database()) as c:
        if not restricted:
            migrate_records(app, c, actor)
        args = [actor]
        where = " AND coalesce(l.state,'active')" + ("='archived'" if selected=='archived' else "!='archived'")
        if cursor:
            where += ' AND (r.created < ? OR (r.created = ? AND r.id < ?))'
            args.extend([cursor[0], cursor[0], cursor[1]])
        rows = c.execute('SELECT r.* FROM personal_task_records r LEFT JOIN personal_task_lifecycle l ON l.actor=r.actor AND l.task=r.id WHERE r.actor=?' + where +
                         ' ORDER BY r.created DESC,r.id DESC LIMIT 6', args).fetchall()
        candidates = []
        for row in rows[:5]:
            record = app.unseal(actor, 'task:' + row['id'], row['document'])
            candidates.append((row['id'], record, record['channel']))
        next_cursor = [rows[4]['created'], rows[4]['id']] if len(rows) > 5 else None
    items = []
    auth = app.request.headers.get('Authorization', '')
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False,
                      headers={'Authorization': auth}) as http:
        who = http.get(app.MATRIX + '/_matrix/client/v3/account/whoami')
        if who.status_code != 200:
            raise app.Rejected('LOGIN_REQUIRED', 401)
        user = who.json().get('user_id', '')
        if channel_identity.actor_for(app, user) != actor:
            raise app.Rejected('FORBIDDEN', 403)
        try:
            robot = channel_identity.credential(app, actor, user)['user_id']
        except channel_identity.IdentityUnavailable:
            robot = None
        for turn, plan, channel in candidates:
            item = {'id': turn, 'name': channel.get('name', '')[:80], 'goal': '',
                    'room_id': None, 'status': 'creation_unknown', 'last_run': None}
            if channel.get('state') == 'pending':
                item['status'] = 'creation_pending' if time.time()-channel.get('updated', 0) < 60 else 'creation_unknown'
            if channel.get('state') == 'created':
                item.update(name='', status='unavailable')
                room = channel.get('room_id')
                try:
                    events = channel_identity.guard(app, http, room, user)
                    creation = next(e for e in events if e.get('type') == 'm.room.create' and e.get('state_key') == '')
                    if creation.get('sender') != user or creation.get('content', {}).get(REQUEST) != channel.get('request'):
                        raise ValueError('TASK_CHANNEL_MISMATCH')
                    task = cooperation.room_task(events)
                    if not task or task['task_id'] != plan.get('task_id'):
                        raise ValueError('TASK_CONTEXT_CHANGED')
                    name = next((e.get('content', {}).get('name') for e in events if e.get('type') == 'm.room.name' and e.get('state_key') == ''), channel.get('name', ''))
                    joined = bool(robot) and any(e.get('type') == 'm.room.member' and e.get('state_key') == robot and e.get('content', {}).get('membership') == 'join' for e in events)
                    task_event = next(e for e in events if e.get('type') == cooperation.TASK_EVENT and e.get('state_key') == '')
                    if not restricted:
                        observe_task(app, actor, turn, task, str(name)[:80], task_event.get('event_id'), plan['version'])
                    if restricted:
                        with app.database(readonly=True) as db:
                            lifecycle = task_lifecycle.current(db, actor, task['task_id'])
                    else:
                        lifecycle = task_lifecycle.read(app, actor, task['task_id'])
                    if (lifecycle['state']=='archived') != (selected=='archived'):continue
                    item.update(name=str(name)[:80], goal=task['fields']['goal'][:1000], room_id=room,
                                status=lifecycle['state'] if lifecycle['state']!='active' else ('awaiting_setup' if joined else 'ai_pending'))
                except (httpx.HTTPError, ValueError, TypeError, KeyError, StopIteration, channel_identity.IdentityUnavailable):
                    pass  # No stale private room contents on a failed live authorization read.
            if not query or item['room_id'] and query in (item['name']+' '+item['goal']).casefold():items.append(item)
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED', 401)
    result = {}
    if not restricted:
        with app.database() as c:
            result = app.snapshot(c, actor)
    result['task_overview'] = {'filter': selected, 'items': items, 'next_cursor': next_cursor, 'checked_at': time.time()}
    return result
