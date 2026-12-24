# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""BC-02: explicit, expiring, revocable authority for the bounded channel-AI phase.

A proposal confirmation is NOT a grant. No grant in this module permits tools,
GitHub access, invitations of humans, writes, merges, or reading private memory.
"""
import time
import uuid

SCOPES = ['create_private_channel', 'join_own_main_ai', 'reply_when_mentioned']
DURATIONS = (3600, 86400, 604800)


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS cooperation_grants (
        actor TEXT NOT NULL, turn TEXT NOT NULL, thread TEXT NOT NULL,
        version INTEGER NOT NULL, revision TEXT NOT NULL, expires REAL NOT NULL,
        revoked INTEGER NOT NULL, room TEXT, PRIMARY KEY(actor,turn))""")


def projection(c, actor, turn, version):
    schema(c)
    row = c.execute('SELECT * FROM cooperation_grants WHERE actor=? AND turn=?', (actor, turn)).fetchone()
    if not row:
        return None
    state = 'revoked' if row['revoked'] else 'expired' if row['expires'] <= time.time() else 'active'
    if row['version'] != version:
        state = 'changed'
    return {'state': state, 'revision': row['revision'], 'expires': row['expires'], 'scopes': SCOPES}


def require(app, c, actor, turn, version, revision=None, room=None):
    schema(c)
    row = c.execute('SELECT * FROM cooperation_grants WHERE actor=? AND turn=?', (actor, turn)).fetchone()
    if (not row or row['revoked'] or row['expires'] <= time.time() or row['version'] != version or
            revision is not None and row['revision'] != revision or
            room is not None and row['room'] != room):
        raise app.Rejected('COOPERATION_AUTHORIZATION_REQUIRED', 409)
    return dict(row)


def valid_binding(app, actor, binding, room, revision=None):
    with app.database() as c:
        grant = require(app, c, actor, binding['turn'], binding['version'], revision, room)
        row = c.execute('SELECT document FROM turns WHERE actor=? AND thread=? AND id=?',
                        (actor, grant['thread'], binding['turn'])).fetchone()
        if not row:
            raise app.Rejected('COOPERATION_AUTHORIZATION_REQUIRED', 409)
        plan = app.unseal(actor, binding['turn'], row['document']).get('cooperation', {})
        if plan.get('state') != 'confirmed' or plan.get('version') != binding['version']:
            raise app.Rejected('COOPERATION_AUTHORIZATION_REQUIRED', 409)
        proposals = []
        for turn in c.execute('SELECT id,document FROM turns WHERE actor=? AND thread=? AND status=? ORDER BY created,id',
                              (actor, grant['thread'], 'succeeded')):
            if app.unseal(actor, turn['id'], turn['document']).get('cooperation'):
                proposals.append(turn['id'])
        if not proposals or proposals[-1] != binding['turn']:
            raise app.Rejected('COOPERATION_AUTHORIZATION_REQUIRED', 409)
        return grant


def handle(app, actor, body):
    if (set(body) != {'action','revision','thread','turn','version','duration'} or
            body['action'] not in ('cooperation_authorize','cooperation_revoke') or
            type(body['duration']) is not int or body['duration'] not in DURATIONS):
        raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        schema(c)
        account = app.account(c, actor)
        if account['revision'] != body['revision'] or account['thread'] != body['thread']:
            raise app.Rejected('CHANGED',409)
        row = c.execute('SELECT document FROM turns WHERE actor=? AND thread=? AND id=? AND status=?',
                        (actor, body['thread'], body['turn'], 'succeeded')).fetchone()
        if not row:
            raise app.Rejected('NOT_FOUND',404)
        plan = app.unseal(actor, body['turn'], row['document']).get('cooperation', {})
        if plan.get('version') != body['version']:
            raise app.Rejected('CHANGED',409)
        if body['action'] == 'cooperation_revoke':
            c.execute('UPDATE cooperation_grants SET revoked=1,revision=? WHERE actor=? AND turn=?',
                      (uuid.uuid4().hex, actor, body['turn']))
        else:
            latest = None
            for turn in c.execute('SELECT id,document FROM turns WHERE actor=? AND thread=? AND status=? ORDER BY created,id',
                                  (actor, body['thread'], 'succeeded')):
                if app.unseal(actor, turn['id'], turn['document']).get('cooperation'):
                    latest = turn['id']
            if latest != body['turn'] or plan.get('state') != 'confirmed':
                raise app.Rejected('CHANGED',409)
            room = plan.get('channel_creation', {}).get('room_id')
            c.execute('INSERT OR REPLACE INTO cooperation_grants VALUES (?,?,?,?,?,?,?,?)',
                      (actor, body['turn'], body['thread'], body['version'], uuid.uuid4().hex,
                       time.time() + body['duration'], 0, room))
        account['revision'] = uuid.uuid4().hex
        app.save(c, actor, account)
        return app.snapshot(c, actor)
