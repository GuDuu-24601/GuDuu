# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import uuid
from unittest.mock import Mock
import pytest
from sqlalchemy import select
from guduu_node_org.channel_invite_links import ChannelInviteLinks
from guduu_node_org.service import OrgError
from guduu_node_org import schema
from test_workspace import linked
from test_workspace_channel_archive import archive

@pytest.fixture
def invites(archive):
    _, channel, child, _, _, linked, http = archive
    associations, events, identity, joined, mxid, room, setup = linked
    manager = ChannelInviteLinks(associations)
    # The member is in the workspace but not yet in this channel.
    child[:] = [e for e in child if e.get('state_key') != mxid(setup[2].subject)]
    def invite(token, target, person):
        assert token == 'test-token' and target == channel
        child.append(dict(type='m.room.member', state_key=mxid(person), event_id='$invitation', content={'membership':'invite'}))
    associations.verifier.invite_member = Mock(side_effect=invite)
    return manager, channel, child, linked, http

def create(invites, mode='approval', capacity=2):
    manager, channel, _, linked, _ = invites
    return manager.create('test-token', linked[5], channel, 3600, capacity, mode, uuid.uuid4().hex)

def member(invites):
    linked = invites[3]; linked[2][0] = linked[4](linked[6][2].subject)

def owner(invites):
    linked = invites[3]; linked[2][0] = linked[4](linked[6][1].subject)

def test_review_invites_once_and_preserves_channel_policy(invites):
    manager, channel, child, linked, _ = invites
    before = copy.deepcopy(child)
    link = create(invites)
    member(invites)
    preview = manager.redeem('test-token', link['code'])
    assert preview['request'] is None and child == before
    row = manager.redeem('test-token', link['code'], True)['request']
    assert row['status'] == 'pending' and child == before
    assert manager.redeem('test-token', link['code'], True)['request'] == row
    owner(invites)
    assert manager.review('test-token', linked[5], channel, row['id'], 'approve')['status'] == 'invited'
    manager.review('test-token', linked[5], channel, row['id'], 'approve')
    assert linked[0].verifier.invite_member.call_count == 1
    assert child[:-1] == before
    with manager.service.engine.connect() as conn:
        saved = dict(conn.execute(select(schema.channel_invite_link)).mappings().one())
        assert saved['used'] == 1 and link['code'] not in str(saved) and 'test-token' not in str(saved)

@pytest.mark.parametrize('action', ['pause', 'revoke', 'expire', 'outside'])
def test_expiry_revocation_pause_and_outside_workspace_block(invites, action):
    manager, channel, _, linked, _ = invites
    link = create(invites)
    if action in ('pause', 'revoke'): manager.change('test-token', linked[5], channel, action, link['link']['id'])
    if action == 'expire': linked[6][6][0] += 3600
    member(invites)
    if action == 'outside': linked[2][0] = linked[4](linked[6][3].subject)
    with pytest.raises(OrgError): manager.redeem('test-token', link['code'], True)
    assert linked[0].verifier.invite_member.call_count == 0


def test_create_idempotency_and_pause_prevents_creation(invites):
    manager, channel, _, linked, _ = invites
    link = create(invites)
    result = manager.create('test-token', linked[5], channel, 3600, 2, 'approval', link['link']['id'])
    assert result['code'] is None and result['link'] == link['link']
    manager.change('test-token', linked[5], channel, 'pause')
    with pytest.raises(OrgError): create(invites)
    manager.change('test-token', linked[5], channel, 'resume')
    assert create(invites)['code']


def test_unknown_invitation_only_inspects_no_replay(invites):
    manager, channel, _, linked, _ = invites
    code = create(invites)['code']; member(invites)
    row = manager.redeem('test-token', code, True)['request']; owner(invites)
    linked[0].verifier.invite_member.side_effect = OrgError('WORKSPACE_UNAVAILABLE', 503)
    assert manager.review('test-token', linked[5], channel, row['id'], 'approve')['status'] == 'uncertain'
    assert manager.review('test-token', linked[5], channel, row['id'], 'approve')['status'] == 'uncertain'
    assert manager.review('test-token', linked[5], channel, row['id'], 'inspect')['status'] == 'uncertain'
    assert linked[0].verifier.invite_member.call_count == 1


def test_direct_requires_host_and_binds_authority(invites):
    manager, channel, _, linked, _ = invites
    with pytest.raises(OrgError, match='DIRECT_UNAVAILABLE'): create(invites, 'direct')
    before = manager._snapshot('test-token', linked[5], channel)
    authority = {**before, 'robot': 'independent-robot'}
    manager._robot_authority = Mock(return_value=(authority, type('Credential', (), {'token':'test-token'})()))
    link = create(invites, 'direct'); member(invites)
    result = manager.redeem('test-token', link['code'], True)
    assert result['request']['status'] == 'invited'
    manager.redeem('test-token', link['code'], True)
    assert linked[0].verifier.invite_member.call_count == 1
    owner(invites); second = create(invites, 'direct'); member(invites)
    manager._robot_authority.return_value = ({**authority, 'ids':['changed']}, type('Credential', (), {'token':'test-token'})())
    with pytest.raises(OrgError, match='AUTHORITY_CHANGED'): manager.redeem('test-token', second['code'], True)


def test_membership_rejoin_cannot_reuse_old_application(invites):
    manager, _, _, linked, _ = invites
    code = create(invites)['code']; member(invites)
    manager.redeem('test-token', code, True)
    linked[1][4]['event_id'] = '$rejoined'
    with pytest.raises(OrgError): manager.redeem('test-token', code, True)


def test_http_scope_and_actual_routes(invites):
    manager, channel, _, linked, http = invites
    headers={'Origin':'https://app.node.test', 'Authorization':'Bearer test-token'}
    response=http.post('/organizations/api/v1/workspace/channel-invites', headers=headers, json=dict(room_id=linked[5], channel=channel, action='create', mode='approval', seconds=3600, capacity=1, request_id=uuid.uuid4().hex, consent=True))
    assert response.status_code == 200
    assert http.get('/organizations/api/v1/workspace/channel-invites', headers=headers, query_string={'room_id':linked[5], 'channel':channel}).status_code == 200
    member(invites)
    assert http.post('/organizations/api/v1/workspace/channel-invite-use', headers=headers, json={'code':response.json['code'], 'action':'submit', 'consent':True}).status_code == 200

@pytest.mark.parametrize('change', ['ordinary', 'foreign', 'archived', 'capacity'])
def test_permission_scope_archive_and_capacity_fail_closed(invites, change):
    manager, channel, _, linked, _ = invites
    if change == 'ordinary':
        member(invites)
        with pytest.raises(OrgError): create(invites)
    elif change == 'foreign':
        with pytest.raises(OrgError): manager.listing('test-token', linked[5], '!foreign:node.test')
    elif change == 'archived':
        from sqlalchemy import insert
        with manager.service.engine.begin() as conn:
            conn.execute(insert(schema.workspace_channel_archive).values(namespace=manager.service.namespace, server_name=manager.verifier.server_name, room_id=linked[5], channel=channel, id='a'*32, actor=linked[6][1].subject, status='archived', created_at=0, plan='{}', archive_event='$archived'))
        with pytest.raises(OrgError): create(invites)
    else:
        link=create(invites, capacity=1); member(invites)
        manager.redeem('test-token', link['code'], True)
        owner(invites)
        with pytest.raises(OrgError, match='LIMIT'): manager.redeem('test-token', link['code'], True)
    assert linked[0].verifier.invite_member.call_count == 0
