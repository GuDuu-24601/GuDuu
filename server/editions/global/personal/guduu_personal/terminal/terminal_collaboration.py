# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-authenticated channel context for a private local terminal.

No private AI memory, credentials, filesystem content or cross-room history.
"""
import hashlib
import json
from urllib.parse import quote
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.channel import channel_scope
from guduu_personal.channel import cooperation
from guduu_personal.memory import task_memory
from guduu_personal.goals import task_sharing
from guduu_personal.prompts.composer_suggestions import read_json


def scoped(app, actor, http, room):
    if type(room) is not str or not room.startswith('!') or len(room) > 255:
        raise app.Rejected('INVALID_REQUEST')
    owner = read_json(app, http, app.MATRIX+'/_matrix/client/v3/account/whoami')['user_id']
    if app.channel_identity.actor_for(app, owner) != actor:
        raise app.Rejected('FORBIDDEN', 403)
    with app.database() as c:
        row = c.execute('SELECT document FROM personal_channel_bindings WHERE actor=? AND room=?', (actor, room)).fetchone()
        if not row:
            raise app.Rejected('CHANNEL_NOT_BOUND', 409)
        binding = app.unseal(actor, 'channel:'+room, row['document'])
    robot = binding.get('user_id')
    if binding.get('owner') != owner or binding.get('state') != 'joined' or not robot:
        raise app.Rejected('CHANNEL_NOT_BOUND', 409)
    events = app.channel_identity.guard(app, http, room, owner, robot)
    return owner, robot, events


def capture(app, actor, room, query=''):
    with httpx.Client(timeout=8, trust_env=False, follow_redirects=False,
                      headers={'Authorization': app.request.headers.get('Authorization', '')}) as http:
        owner, robot, events = scoped(app, actor, http, room)
        epoch = channel_scope.epoch(room, events)
        name = next((e.get('content', {}).get('name') for e in events if e.get('type') == 'm.room.name'), room)
        task = cooperation.room_task(events)
        ctx = task_memory.context(app, http, actor, owner, robot, room) if task else None
        memory = task_memory.recall(app, http, actor, owner, robot, room, query=query) if ctx else None
        with app.database() as c:
            shared = task_sharing.material(c, app, actor, ctx, room)
        timeline = read_json(app, http, app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room, safe='')+'/messages?dir=b&limit=20')
        messages = []
        members = {e.get('state_key') for e in events if e.get('type')=='m.room.member' and e.get('content', {}).get('membership')=='join'}
        for event in reversed(timeline.get('chunk', [])):
            if event.get('sender') not in members or event.get('content', {}).get('co.guduu.terminal_report.v1'):
                continue
            try:
                source = task_memory.canonical(app, http, room, event.get('event_id', ''))
            except (ValueError, httpx.HTTPError):
                continue
            messages.append(source)
        _, _, latest = scoped(app, actor, http, room)
        channel_scope.require_same(room, latest, epoch)
    result = {'room':room, 'name':name, 'audience':epoch, 'task':task, 'memory':memory,
              'shared':shared, 'messages':messages[-12:]}
    result['version'] = hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return result


def handle(app, actor, body):
    if set(body) != {'action','revision','channel'}:
        raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        account = app.account(c, actor)
        if not account.get('enabled') or account['revision'] != body['revision']:
            raise app.Rejected('CHANGED',409)
    if body['action']=='local_coding_scope':
        with httpx.Client(timeout=8,trust_env=False,follow_redirects=False,headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
            scoped(app,actor,http,body['channel'])
        value=None
    else:
        value = capture(app, actor, body['channel'])
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED',401)
    with app.database() as c:
        account = app.account(c, actor)
        if not account.get('enabled') or account['revision'] != body['revision']:
            raise app.Rejected('CHANGED',409)
    return {'terminal_channel':value}
