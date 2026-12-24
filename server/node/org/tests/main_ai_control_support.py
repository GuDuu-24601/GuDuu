# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared fixtures for Main AI authority, supervisor, connector and harness tests.

Uses the real channel conversation sealing and locking with SQLite, and a
membership fake whose snapshots can change between calls to model live
membership rechecks.
"""
import json
from types import MethodType, SimpleNamespace
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import Flask
from sqlalchemy import create_engine

from guduu_node_org.channel_ai_authority import ChannelAIAuthority
from guduu_node_org.channel_ai_conversation import ChannelAIConversation
from guduu_node_org.channel_ai_schema import metadata as conversation_metadata
from guduu_node_org.channel_ai_agent_schema import metadata as agent_metadata
from guduu_node_org.channel_ai_web import blueprint
from guduu_node_org.service import OrgError

ORIGIN = 'https://app.test'
TOKENS = {'owner-token': 'guduu1owner', 'other-token': 'guduu1other'}


def snapshot(actor, fingerprint, *, manager=True, personal=True, members=None):
    members = members or {actor: dict(bindings=['$join-' + actor], name=actor)}
    return dict(actor=actor, manager=manager, personal=personal, members=members, fingerprint=fingerprint,
                link='$create')


class Membership:
    def __init__(self):
        self.snaps = {}
        self.calls = []

    def set(self, token, room, snap, channel=None):
        self.snaps[(token, room, channel or room)] = snap

    def drop(self, token, room, channel=None):
        self.snaps.pop((token, room, channel or room), None)

    def snapshot(self, token, room, channel, write=False):
        self.calls.append((token, room, channel, write))
        snap = self.snaps.get((token, room, channel))
        if snap is None:
            raise OrgError('FORBIDDEN', 403)
        if write and not snap['manager']:
            raise OrgError('FORBIDDEN', 403)
        return dict(snap)


def account(token):
    if token not in TOKENS:
        raise OrgError('LOGIN_REQUIRED', 401)
    return TOKENS[token]


def environment(*, install=('authority',), clock=None):
    from guduu_node_org import main_ai_control_schema as schema
    engine = create_engine('sqlite://')
    conversation_metadata.create_all(engine)
    agent_metadata.create_all(engine)
    installers = dict(authority=schema.install_authority,
                      supervisor=getattr(schema, 'install_supervisor', None),
                      connectors=getattr(schema, 'install_connectors', None))
    for name in install:
        installers[name](engine)
    now = clock or [1000]
    membership = Membership()
    verifier = SimpleNamespace(server_name='matrix.test', account=account)
    authority = SimpleNamespace(snapshot=membership.snapshot, verifier=verifier,
                                audience=ChannelAIAuthority.audience, visible=ChannelAIAuthority.visible)
    room_state = {}
    lifecycle = SimpleNamespace(_events=lambda token, ch: dict(room_state.get(ch, {})))
    tasks = SimpleNamespace(service=SimpleNamespace(namespace='test', engine=engine), verifier=verifier, lifecycle=lifecycle,
                            _scope=lambda t, r, ch: (t.c.namespace == 'test', t.c.server_name == 'matrix.test',
                                                     t.c.room_id == r, t.c.channel == ch))
    c = SimpleNamespace(engine=engine, cipher=AESGCM(b'7' * 32), clock=lambda: now[0], tasks=tasks,
                        authority=authority)
    for name in ('values', 'where', 'lock', 'seal', 'open'):
        setattr(c, name, MethodType(getattr(ChannelAIConversation, name), c))
    service = SimpleNamespace(conversation=c, agent=None)
    return SimpleNamespace(service=service, membership=membership, engine=engine, now=now, c=c,
                           room_state=room_state)


def client(service):
    app = Flask(__name__)
    app.register_blueprint(blueprint(service, {ORIGIN}))
    return app.test_client()


def headers(token='owner-token'):
    return {'Authorization': 'Bearer ' + token, 'Origin': ORIGIN}


def dumps(value):
    return json.dumps(value, sort_keys=True)
