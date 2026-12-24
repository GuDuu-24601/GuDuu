# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Personal channel identity binding. Credentials are provisioned on authenticated demand, never human sessions.

This module does not borrow organization robots, create fake room members, or copy
private conversations. A missing dedicated identity leaves an explicit pending binding.
"""
import hashlib
import hmac
import json
import os
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote

from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.accounts import personal_avatar
from guduu_personal.channel import main_identity_queue, private_chat_transport


class IdentityUnavailable(Exception):
    pass


def actor_for(app, user):
    return hmac.new(app.KEY, ('personal-v1:' + app.SERVER + ':' + user).encode(), hashlib.sha256).hexdigest()


def credential(app, actor, owner):
    path = os.environ.get('PERSONAL_CHANNEL_IDENTITIES')
    if not path:
        raise IdentityUnavailable('PERSONAL_CHANNEL_IDENTITY_NOT_CONFIGURED')
    raw = json.loads(Path(path).read_text())
    if type(raw) is not dict or raw.get('version') != 1 or type(raw.get('identities')) is not list:
        raise IdentityUnavailable('INVALID_IDENTITY_REGISTRY')
    rows = raw['identities']
    matches = [r for r in rows if r.get('owner') == owner]
    if len(matches) != 1 or actor_for(app, owner) != actor:
        raise IdentityUnavailable('PERSONAL_CHANNEL_IDENTITY_NOT_PROVISIONED')
    row = matches[0]
    robot = row.get('user_id')
    if (row.get('kind') != 'personal-main-ai' or type(robot) is not str or
            not robot.startswith('@') or not robot.endswith(':' + app.SERVER) or
            robot == owner or type(row.get('access_token')) is not str or
            not row['access_token'] or sum(r.get('user_id') == robot for r in rows) != 1):
        raise IdentityUnavailable('INVALID_IDENTITY_BINDING')
    return row


def prepare_credential(app, actor, owner):
    """Provision only a missing, authenticated owner's binding; never replace one."""
    try:
        return credential(app, actor, owner)
    except IdentityUnavailable as error:
        if (str(error) != 'PERSONAL_CHANNEL_IDENTITY_NOT_PROVISIONED' or
                actor_for(app, owner) != actor or
                any(row.get('owner') == owner or row.get('user_id') == owner for row in registry())):
            raise
    state = main_identity_queue.request_state(app.SERVER, owner, enqueue=True)
    deadline = time.monotonic() + 25
    while state['state'] in ('pending', 'ready'):
        try:
            return credential(app, actor, owner)
        except IdentityUnavailable:
            if time.monotonic() >= deadline or state['state'] == 'ready':
                break
        time.sleep(0.5)
        state = main_identity_queue.request_state(app.SERVER, owner)
    raise IdentityUnavailable('PERSONAL_CHANNEL_IDENTITY_PENDING')


def install(app):
    with app.database() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS personal_channel_bindings (
            actor TEXT NOT NULL, room TEXT NOT NULL, document TEXT NOT NULL,
            PRIMARY KEY(actor,room))""")


        schema = c.execute("SELECT sql FROM sqlite_master WHERE name='personal_channel_bindings'").fetchone()
        if schema and 'UNIQUE(room)' in schema['sql']:
            c.execute('CREATE TABLE personal_channel_bindings_v2 (actor TEXT NOT NULL, room TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY(actor,room))')
            c.execute('INSERT INTO personal_channel_bindings_v2 SELECT actor,room,document FROM personal_channel_bindings')
            c.execute('CREATE TABLE IF NOT EXISTS personal_channel_bindings_v1_archive AS SELECT * FROM personal_channel_bindings')
            c.execute('DROP TABLE personal_channel_bindings')
            c.execute('ALTER TABLE personal_channel_bindings_v2 RENAME TO personal_channel_bindings')


def save(app, actor, room, document):
    with app.database() as c:
        c.execute('INSERT OR REPLACE INTO personal_channel_bindings VALUES (?,?,?)',
                  (actor, room, app.seal(actor, 'channel:' + room, document)))


def registry():
    path = os.environ.get('PERSONAL_CHANNEL_IDENTITIES')
    raw = json.loads(Path(path).read_text()) if path else {}
    return raw.get('identities', []) if raw.get('version') == 1 else []


def _guard(app, http, room, owner, robot, kind):
    response = http.get(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/state')
    response.raise_for_status()
    events = response.json()
    def state(kind, key=''):
        found = [r for r in events if r.get('type') == kind and r.get('state_key') == key]
        if len(found) != 1:
            raise IdentityUnavailable('CHANNEL_STATE_UNAVAILABLE')
        return found[0]
    creation = state('m.room.create')
    content = creation['content']
    if (content.get('co.guduu.kind') != kind or
            content.get('co.guduu.organization') or content.get('co.guduu.encrypted') or content.get('type') or
            content.get('m.federate') is not False or
            state('m.room.join_rules')['content'].get('join_rule') != 'invite' or
            state('m.room.history_visibility')['content'].get('history_visibility') not in ('joined', 'shared') or
            state('m.room.member', owner)['content'].get('membership') != 'join' or
            any(e.get('type') == 'm.space.parent' and e.get('content', {}).get('via') for e in events)):
        raise IdentityUnavailable('NOT_OWNED_PRIVATE_CHANNEL')
    # Encrypted / disappearing conversations never enroll or execute a personal AI.
    if any(e.get('type') == 'm.room.encryption' or
           (e.get('type') in ('co.guduu.channel_expiry.v1', 'co.guduu.conversation_expiry.v1') and
            e.get('content', {}).get('mode', 'off') != 'off') for e in events):
        raise IdentityUnavailable('PRIVATE_CONVERSATION_EXCLUDED')
    if robot and state('m.room.member', robot)['content'].get('membership') != 'join':
        raise IdentityUnavailable('AI_NOT_JOINED')
    return events


def guard(app, http, room, owner, robot=None):
    """Channels only. Memory, reports, tasks and optional replies all pass here, so a
    private chat between people is refused before anything in it is read."""
    return _guard(app, http, room, owner, robot, 'personal')


def guard_private(app, http, room, owner, robot=None):
    """A private chat that holds exactly its two people and, at most, their own AI avatars."""
    events = _guard(app, http, room, owner, robot, 'direct.v1')
    pair = next(e for e in events if e.get('type') == 'm.room.create')['content'].get('co.guduu.direct.participants')
    if type(pair) is not list or len(pair) != 2 or any(type(p) is not str for p in pair) or len(set(pair)) != 2 or owner not in pair:
        raise IdentityUnavailable('INVALID_DIRECT_PARTICIPANTS')
    members = {e.get('state_key'): e.get('content', {}).get('membership') for e in events if e.get('type') == 'm.room.member'}
    if any(members.get(person) != 'join' for person in pair):
        raise IdentityUnavailable('DIRECT_INVITATION_PENDING')
    avatars = {r.get('user_id') for r in registry() if r.get('owner') in pair and r.get('kind') == 'personal-main-ai'}
    if any(value in ('join', 'invite') and user not in avatars | set(pair) for user, value in members.items()):
        raise IdentityUnavailable('INVALID_DIRECT_MEMBERS')
    return events


def is_private(app, http, room):
    """Only the room's own immutable creation event decides which rules apply."""
    try:
        with private_chat_transport.room(room):
            response = http.get(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='') + '/state')
            response.raise_for_status()
            return any(e.get('type') == 'm.room.create' and e.get('content', {}).get('co.guduu.kind') == 'direct.v1' for e in response.json())
    except Exception:
        return False


def recognized_avatars(app, http, room):
    """AI accounts this homeserver accepts in the private chat. Its rules stop all sending
    when anyone unknown joins, so an avatar is never invited before they know it."""
    response = http.get(app.MATRIX + '/_synapse/client/guduu-direct-privacy', params={'room': room})
    response.raise_for_status()
    value = response.json()
    avatars = value.get('assistants')
    if value.get('version') != 1 or value.get('enforced') is not True or value.get('allowed') is not True or type(avatars) is not list:
        return set()
    return {v for v in avatars if type(v) is str}


def attach(app, actor, owner, room, owner_http, name, check=None):
    """Default owner AI enrollment; safe to repeat for the same dedicated AI and room."""
    check = check or guard
    install(app)
    check(app, owner_http, room, owner)
    doc = {'owner': owner, 'state': 'awaiting_identity', 'updated': time.time()}
    save(app, actor, room, doc)
    try:
        row = prepare_credential(app, actor, owner)
        robot = row['user_id']
        with httpx.Client(timeout=20, trust_env=False, follow_redirects=False,
                          headers={'Authorization': 'Bearer ' + row['access_token']}) as bot:
            who = bot.get(app.MATRIX + '/_matrix/client/v3/account/whoami')
            who.raise_for_status()
            if who.json().get('user_id') != robot or who.json().get('is_guest'):
                raise IdentityUnavailable('AI_IDENTITY_MISMATCH')
            events = check(app, owner_http, room, owner)
            membership = next((e.get('content', {}).get('membership') for e in events
                               if e.get('type') == 'm.room.member' and e.get('state_key') == robot), None)
            if membership in ('leave', 'ban'):
                # Opening a channel is not permission to undo an explicit removal.
                # A new invitation from a permitted member is required to rejoin.
                doc.update(state='removed' if membership == 'leave' else 'blocked', user_id=robot)
                save(app, actor, room, doc)
                return {k: doc[k] for k in ('state', 'user_id')}
            if membership not in ('join', 'invite'):
                owner_http.post(app.MATRIX + '/_matrix/client/v3/rooms/' + quote(room, safe='') +
                                '/invite', json={'user_id': robot}).raise_for_status()
            # The dedicated AI accepts its own invitation; never impersonate its owner.
            if membership != 'join':
                bot.post(app.MATRIX + '/_matrix/client/v3/join/' + quote(room, safe=''), json={}).raise_for_status()
            check(app, bot, room, owner, robot)
            wanted = display_name(owner, name, events)
            current = next((e.get('content', {}).get('displayname') for e in events if e.get('type') == 'm.room.member' and e.get('state_key') == robot), None)
            if current != wanted:
                bot.put(app.MATRIX + '/_matrix/client/v3/profile/' + quote(robot, safe='') + '/displayname',
                        json={'displayname': wanted}).raise_for_status()
            try:
                personal_avatar.sync(app, actor, row, bot)
            except Exception:
                pass  # Existing identity worker retries; membership has already succeeded.
            doc.update(state='joined', user_id=robot)
    except Exception:
        # Do not expose provider errors or credentials; joining may have succeeded.
        doc['state'] = 'awaiting_identity'
    doc['updated'] = time.time()
    save(app, actor, room, doc)
    return {k: doc[k] for k in ('state', 'user_id') if k in doc}


def explicit_mention(event, robot):
    """Only structured, addressed user text. Ignore edits, bots' notices and old redactions."""
    content = event.get('content', {})
    return (event.get('type') == 'm.room.message' and event.get('sender') != robot and
            content.get('msgtype') == 'm.text' and
            type(content.get('body')) is str and 0 < len(content['body']) <= 12000 and
            robot in content.get('m.mentions', {}).get('user_ids', []) and
            content.get('m.relates_to', {}).get('rel_type') != 'm.replace' and
            not event.get('unsigned', {}).get('redacted_because'))


def private_pair_message(event, events, owner, robot):
    """Only the bound owner's normal text in a two-member channel is implicit address."""
    members = [e for e in events if e.get('type') == 'm.room.member'
               and e.get('content', {}).get('membership') in ('join', 'invite')]
    if (owner == robot or len(members) != 2 or
            {e.get('state_key') for e in members} != {owner, robot} or
            any(e.get('content', {}).get('membership') != 'join' for e in members) or
            event.get('sender') != owner):
        return False
    content = event.get('content', {})
    mentions = content.get('m.mentions', {})
    if not isinstance(mentions, dict) or mentions.get('room') or mentions.get('user_ids'):
        return False
    return (event.get('type') == 'm.room.message' and content.get('msgtype') == 'm.text'
            and isinstance(content.get('body'), str) and 0 < len(content['body'].strip()) <= 12000
            and content.get('m.relates_to', {}).get('rel_type') != 'm.replace'
            and not event.get('unsigned', {}).get('redacted_because'))


def display_name(owner, name, events):
    member = next((e.get('content', {}) for e in events if e.get('type') == 'm.room.member' and e.get('state_key') == owner), {})
    nickname = member.get('displayname') or owner.split(':')[0].lstrip('@')
    return (name or 'GuDuu')[:32] + '（' + str(nickname)[:64] + '的 AI 分身）'


def ensure(app, actor, body):
    """A verified human may enroll the registered AIs of current joined humans only."""
    if set(body) != {'action', 'revision', 'room'} or type(body['room']) is not str or not body['room'].startswith('!') or len(body['room']) > 512:
        raise app.Rejected('INVALID_REQUEST')
    room = body['room']
    with httpx.Client(timeout=20, trust_env=False, follow_redirects=False,
                      headers={'Authorization': app.request.headers.get('Authorization', '')}) as http, ExitStack() as scope:
        who = http.get(app.MATRIX + '/_matrix/client/v3/account/whoami')
        if who.status_code != 200:
            raise app.Rejected('LOGIN_REQUIRED', 401)
        caller = who.json().get('user_id', '')
        if actor_for(app, caller) != actor:
            raise app.Rejected('FORBIDDEN', 403)
        check = guard_private if is_private(app, http, room) else guard
        if check is guard_private:
            # The node's own homeserver requests for this one chat pass the privacy boundary.
            scope.enter_context(private_chat_transport.room(room))
        try:
            events = check(app, http, room, caller)
        except Exception:
            raise app.Rejected('FORBIDDEN', 403)
        if body['action'] == 'personal_channel_ensure':
            # Only this verified caller may request a new identity. Other joined
            # humans retain their independently provisioned bindings.
            try:
                prepare_credential(app, actor, caller)
            except IdentityUnavailable:
                pass
        recognized = None
        if check is guard_private and body['action'] == 'personal_channel_ensure':
            try:
                recognized = recognized_avatars(app, http, room)
            except Exception:
                recognized = set()
        rows = []
        joined = {e.get('state_key') for e in events if e.get('type') == 'm.room.member' and e.get('content', {}).get('membership') == 'join'}
        for entry in registry():
            owner = entry.get('owner')
            if owner not in joined:
                continue
            target = actor_for(app, owner)
            try:
                registered = credential(app, target, owner)
                with app.database() as c:
                    name = app.account(c, target).get('name', 'GuDuu')
                result = {'state': 'known'}
                if body['action'] == 'personal_channel_ensure':
                    if recognized is not None and registered['user_id'] not in recognized:
                        result = {'state': 'awaiting_homeserver'}
                    else:
                        result = attach(app, target, owner, room, http, name, check)
                rows.append({'owner': owner, 'user_id': registered['user_id'], 'name': name,
                             'display_name': display_name(owner, name, events), 'state': result['state']})
            except IdentityUnavailable:
                continue
    known_robots = {r.get('user_id') for r in registry()}
    missing = sorted(joined - known_robots - {r['owner'] for r in rows})
    # No private settings, credentials, memories or another account's snapshot is returned.
    return {'channel_connection': {'room': room, 'state': 'joined' if rows and not missing and all(r['state'] == 'joined' for r in rows) else 'pending'},
            'channel_identities': rows, 'unavailable_owners': missing}
