# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
from urllib.parse import unquote
import pytest
from flask import Flask
from sqlalchemy import select
from guduu_node_org.workspace_handover import WorkspaceHandovers
from guduu_node_org.workspace_web import blueprint
from guduu_node_org import schema
from guduu_node_org.service import OrgError
from test_workspace import linked


@pytest.fixture
def handover(linked):
    associations, events, identity, joined, mxid, room, setup = linked
    channel = '!channel:node.test'
    events[0]['content']['room_version'] = '11'
    events.append({'type':'m.space.child','state_key':channel,'content':{'via':['node.test']}})
    states = {room: events, channel: copy.deepcopy(events[:-1])}
    states[channel][0]['content'] = {'co.guduu.organization':room,'room_version':'11'}
    original = associations.verifier.transport
    def transport(path, token):
        if path.endswith('/state'):
            return copy.deepcopy(states[unquote(path.split('/')[2])])
        return original(path, token)
    writes = []
    def put(token, rid, kind, content):
        writes.append(rid)
        next(e for e in states[rid] if e['type']==kind)['content'] = copy.deepcopy(content)
    associations.verifier.transport = transport
    associations.verifier.put_state = put
    before = associations.inspect('test-token', room)
    associations.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])
    return WorkspaceHandovers(associations), identity, states, writes, mxid, room, channel, setup


def offer(f):
    h, identity, states, writes, mxid, room, channel, setup = f
    return h.change('test-token',room,'offer',target=setup[2].subject)['handovers'][0]['id']


def test_consent_then_channel_then_organization(handover):
    h, identity, states, writes, mxid, room, channel, setup = handover
    operation = offer(handover)
    assert not writes
    with pytest.raises(OrgError): h.change('test-token',room,'step',operation=operation)
    identity[0]=mxid(setup[2].subject)
    h.change('test-token',room,'accept',operation=operation)
    assert not writes
    with pytest.raises(OrgError): h.change('test-token',room,'step',operation=operation)
    identity[0]=mxid(setup[1].subject)
    first=h.change('test-token',room,'step',operation=operation)
    assert first['handovers'][0]['status']=='executing' and writes==[channel]
    last=h.change('test-token',room,'step',operation=operation)
    assert last['handovers'][0]['status']=='completed' and writes==[channel,room]
    assert not last['can_offer']
    h.change('test-token',room,'step',operation=operation)
    assert writes==[channel,room]
    for state in states.values():
        users=next(e for e in state if e['type']=='m.room.power_levels')['content']['users']
        assert users[mxid(setup[1].subject)]==0 and users[mxid(setup[2].subject)]==100


def test_timeout_after_external_write_recovers_without_repeating_write(handover):
    h, identity, states, writes, mxid, room, channel, setup = handover
    operation=offer(handover)
    identity[0]=mxid(setup[2].subject);h.change('test-token',room,'accept',operation=operation)
    identity[0]=mxid(setup[1].subject)
    original=h.verifier.put_state
    def timeout(*args):
        original(*args)
        raise OrgError('WORKSPACE_UNAVAILABLE',503)
    h.verifier.put_state=timeout
    with pytest.raises(OrgError):h.change('test-token',room,'step',operation=operation)
    h.verifier.put_state=original
    result=h.change('test-token',room,'step',operation=operation)
    assert writes==[channel] and result['handovers'][0]['completed_rooms']==1


@pytest.mark.parametrize('case',['nonmember','peer_admin','version','scope'])
def test_unsafe_channel_blocks_offer_without_any_write(handover,case):
    h, identity, states, writes, mxid, room, channel, setup=handover
    if case=='nonmember':states[channel]=[e for e in states[channel] if e.get('state_key')!=mxid(setup[2].subject)]
    if case=='peer_admin':states[channel][2]['content']['users'][mxid(setup[2].subject)]=100
    if case=='version':states[channel][0]['content']['room_version']='12'
    if case=='scope':states[channel][0]['content']['co.guduu.organization']='!other:node.test'
    with pytest.raises(OrgError):offer(handover)
    assert not writes


@pytest.mark.parametrize('action',['cancel','decline'])
def test_cancel_decline_and_duplicate_offer(handover,action):
    h, identity, states, writes, mxid, room, channel, setup=handover
    operation=offer(handover)
    with pytest.raises(OrgError,match='HANDOVER_PENDING'):offer(handover)
    if action=='decline':identity[0]=mxid(setup[2].subject)
    h.change('test-token',room,action,operation=operation)
    with pytest.raises(OrgError):h.change('test-token',room,'accept',operation=operation)
    assert not writes


def test_expiry_and_changed_permissions_block_accept(handover):
    h, identity, states, writes, mxid, room, channel, setup=handover
    operation=offer(handover);identity[0]=mxid(setup[2].subject)
    states[room][2]['content']['kick']=75
    with pytest.raises(OrgError,match='WORKSPACE_CHANGED'):h.change('test-token',room,'accept',operation=operation)
    del states[room][2]['content']['kick'];setup[6][0]+=8*86400
    with pytest.raises(OrgError,match='HANDOVER_UNAVAILABLE'):h.change('test-token',room,'accept',operation=operation)
    assert not writes


def test_drift_in_completed_channel_blocks_final_transfer(handover):
    h, identity, states, writes, mxid, room, channel, setup=handover
    operation=offer(handover);identity[0]=mxid(setup[2].subject);h.change('test-token',room,'accept',operation=operation)
    identity[0]=mxid(setup[1].subject);h.change('test-token',room,'step',operation=operation)
    states[channel][2]['content']['kick']=90
    with pytest.raises(OrgError,match='WORKSPACE_CHANGED'):h.change('test-token',room,'step',operation=operation)
    assert writes==[channel]




def test_final_write_timeout_is_recoverable_after_sender_loses_admin(handover):
    h, identity, states, writes, mxid, room, channel, setup=handover
    operation=offer(handover);identity[0]=mxid(setup[2].subject);h.change('test-token',room,'accept',operation=operation)
    identity[0]=mxid(setup[1].subject);h.change('test-token',room,'step',operation=operation)
    original=h.verifier.put_state
    def lost_response(*args):
        original(*args);raise OrgError('WORKSPACE_UNAVAILABLE',503)
    h.verifier.put_state=lost_response
    with pytest.raises(OrgError):h.change('test-token',room,'step',operation=operation)
    assert not h.verifier.verify('test-token',room)['manager']
    h.verifier.put_state=original
    result=h.change('test-token',room,'step',operation=operation)
    assert result['handovers'][0]['status']=='completed' and writes==[channel,room]


def test_concurrent_offers_cannot_create_two_active_transfers(handover):
    from concurrent.futures import ThreadPoolExecutor
    def attempt():
        try:return offer(handover)
        except OrgError as exc:return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:attempt(),range(2)))
    assert results.count('HANDOVER_PENDING')==1


def test_recipient_losing_completed_channel_membership_blocks_final_step(handover):
    h, identity, states, writes, mxid, room, channel, setup=handover
    operation=offer(handover);identity[0]=mxid(setup[2].subject);h.change('test-token',room,'accept',operation=operation)
    identity[0]=mxid(setup[1].subject);h.change('test-token',room,'step',operation=operation)
    next(e for e in states[channel] if e.get('state_key')==mxid(setup[2].subject))['content']['membership']='leave'
    with pytest.raises(OrgError):h.change('test-token',room,'step',operation=operation)
    assert writes==[channel]


def test_pending_inbox_is_private_read_only_and_does_not_require_room_access(handover):
    h, identity, states, writes, mxid, room, channel, setup = handover
    operation = offer(handover)
    sender = h.pending('test-token')['handovers']
    assert len(sender) == 1 and sender[0]['room_id'] == room
    assert sender[0]['receipt']['id'] == operation and sender[0]['receipt']['is_sender']
    identity[0] = mxid(setup[2].subject)
    recipient = h.pending('test-token')['handovers']
    assert recipient[0]['receipt']['is_recipient'] and not recipient[0]['receipt']['is_sender']
    # No room-state fetch is needed to view one's own operation receipt.
    original = h.verifier.transport
    def account_only(path, token):
        assert path == '/account/whoami'
        return original(path, token)
    h.verifier.transport = account_only
    assert h.pending('test-token') == {'handovers': recipient}
    identity[0] = mxid(setup[3].subject)
    assert h.pending('test-token') == {'handovers': []}
    assert not writes


@pytest.mark.parametrize('status,visible', [('pending', False), ('accepted', True), ('executing', True),
    ('completed', False), ('declined', False), ('cancelled', False)])
def test_inbox_excludes_closed_and_expired_offers_but_keeps_accepted_work(handover, status, visible):
    from sqlalchemy import update
    h, identity, states, writes, mxid, room, channel, setup = handover
    operation = offer(handover)
    with setup[0].engine.begin() as conn:
        conn.execute(update(schema.workspace_handover).values(status=status))
    setup[6][0] += 8 * 86400
    rows = h.pending('test-token')['handovers']
    assert bool(rows) is visible
    if visible: assert rows[0]['receipt']['id'] == operation
    assert not writes


def test_inbox_scopes_namespace_server_and_requires_active_person(handover):
    from sqlalchemy import insert
    h, identity, states, writes, mxid, room, channel, setup = handover
    operation = offer(handover)
    with setup[0].engine.begin() as conn:
        link = dict(conn.execute(select(schema.workspace_link)).mappings().one())
        receipt = dict(conn.execute(select(schema.workspace_handover)).mappings().one())
        for changed in [{'namespace': 'other'}, {'server_name': 'elsewhere.test'}]:
            conn.execute(insert(schema.workspace_link).values(**{**link, **changed, 'organization_id': 'other-' + changed.get('namespace', changed.get('server_name'))}))
            conn.execute(insert(schema.workspace_handover).values(**{**receipt, **changed}))
    assert [r['receipt']['id'] for r in h.pending('test-token')['handovers']] == [operation]
    setup[5].pop(setup[1].subject)
    with pytest.raises(OrgError, match='IDENTITY_UNAVAILABLE'): h.pending('test-token')
    assert not writes






@pytest.mark.parametrize('removed', [{}, {'order': 'a'}, {'via': [], 'suggested': True}])
def test_removed_child_metadata_is_not_transferred(handover, removed):
    h, identity, states, writes, mxid, room, channel, setup = handover
    next(event for event in states[room] if event['type'] == 'm.space.child')['content'] = removed
    operation = offer(handover)
    identity[0] = mxid(setup[2].subject)
    h.change('test-token', room, 'accept', operation=operation)
    identity[0] = mxid(setup[1].subject)
    result = h.change('test-token', room, 'step', operation=operation)
    assert result['handovers'][0]['status'] == 'completed'
    assert writes == [room]
    assert states[channel][2]['content']['users'][mxid(setup[1].subject)] == 100


@pytest.mark.parametrize('content', [{'via': None}, {'via': 'node.test'}, {'via': [None]}, {'via': ['']}, {'via': ['a' * 256]}])
def test_malformed_child_blocks_transfer_without_writes(handover, content):
    h, identity, states, writes, mxid, room, channel, setup = handover
    next(event for event in states[room] if event['type'] == 'm.space.child')['content'] = content
    with pytest.raises(OrgError, match='WORKSPACE_UNAVAILABLE'):
        offer(handover)
    assert not writes


def test_removing_child_after_consent_stops_transfer(handover):
    h, identity, states, writes, mxid, room, channel, setup = handover
    operation = offer(handover)
    identity[0] = mxid(setup[2].subject)
    h.change('test-token', room, 'accept', operation=operation)
    identity[0] = mxid(setup[1].subject)
    next(event for event in states[room] if event['type'] == 'm.space.child')['content'] = {'via': [], 'order': 'a'}
    with pytest.raises(OrgError, match='WORKSPACE_CHANGED'):
        h.change('test-token', room, 'step', operation=operation)
    assert not writes
