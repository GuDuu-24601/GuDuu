# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from flask import Flask
from sqlalchemy import select

from test_workspace import linked
from test_workspace_handover import handover, offer
from guduu_node_org.service import Actor, OrgError
from guduu_node_org.workspace_delegation import WorkspaceDelegations, revoke_workspace_grants
from guduu_node_org.workspace_web import blueprint
from guduu_node_org.schema import workspace_delegation


@pytest.fixture
def delegated(linked):
    associations, events, identity, joined, mxid, room, setup = linked
    before = associations.inspect('test-token', room)
    associations.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])
    service = WorkspaceDelegations(associations)
    grant = service.grant('test-token', room, agent=setup[4], kind='user', seconds=3600)
    return service, grant, linked


def test_authenticated_agent_requires_matching_human_and_operation(delegated):
    service, grant, (_, _, identity, _, mxid, room, setup) = delegated
    actor = Actor(setup[4], setup[1].subject)
    service.authorize('test-token', room, actor, 'org.read')
    for invalid_actor, operation in [(actor, 'members.invite'), (Actor(setup[4]), 'org.read'),
                                      (Actor(setup[1].subject), 'org.read'),
                                      (Actor(setup[4], setup[2].subject), 'org.read')]:
        with pytest.raises(OrgError):
            service.authorize('test-token', room, invalid_actor, operation)
    identity[0] = mxid(setup[2].subject)
    assert service.inspect('test-token', room)['grants'] == []
    with pytest.raises(OrgError):
        service.revoke('test-token', room, grant['id'])


@pytest.mark.parametrize('change', ['exit', 'rejoin', 'power', 'disabled_agent', 'expired'])
def test_grants_fail_closed_on_membership_authority_and_identity_changes(delegated, change):
    service, grant, (_, events, _, joined, _, room, setup) = delegated
    if change == 'exit': joined[0] = []
    if change == 'rejoin': events[3]['event_id'] = '$rejoined'
    if change == 'power': events[2]['event_id'] = '$new_power'
    if change == 'disabled_agent': setup[5].pop(setup[4])
    if change == 'expired': setup[6][0] += 3600
    with pytest.raises(OrgError):
        service.authorize('test-token', room, Actor(setup[4], setup[1].subject), 'org.read')


def test_former_member_can_revoke_but_cannot_authorize_again(delegated):
    service, grant, (_, _, _, joined, _, room, setup) = delegated
    joined[0] = []
    assert service.revoke('test-token', room, grant['id']) == {'revoked': True}
    joined[0] = [room]
    with pytest.raises(OrgError):
        service.authorize('test-token', room, Actor(setup[4], setup[1].subject), 'org.read')


def test_member_cannot_authorize_organization_agent_or_use_person_identity(delegated):
    service, _, (_, _, identity, _, mxid, room, setup) = delegated
    identity[0] = mxid(setup[2].subject)
    with pytest.raises(OrgError, match='FORBIDDEN'):
        service.grant('test-token', room, agent=setup[4], kind='organization', seconds=3600)
    with pytest.raises(OrgError, match='INVALID_DELEGATION_IDENTITY'):
        service.grant('test-token', room, agent=setup[1].subject, kind='user', seconds=3600)
    assert service.grant('test-token', room, agent=setup[4], kind='user', seconds=3600)['status'] == 'active'


@pytest.mark.parametrize('seconds', [True, 0, -1, 86401, '3600', None])
def test_duration_is_bounded(delegated, seconds):
    service, _, (_, _, _, _, _, room, setup) = delegated
    with pytest.raises(OrgError, match='INVALID_REQUEST'):
        service.grant('test-token', room, agent=setup[4], kind='user', seconds=seconds)


def test_other_namespace_and_organization_cannot_use_grant(delegated):
    service, _, (associations, _, _, _, _, room, setup) = delegated
    associations.service.namespace = 'another-node'
    with pytest.raises(OrgError):
        service.authorize('test-token', room, Actor(setup[4], setup[1].subject), 'org.read')
    with pytest.raises(OrgError):
        service.authorize('test-token', '!other:node.test', Actor(setup[4], setup[1].subject), 'org.read')


def test_transition_revocation_persists_and_does_not_change_rights(delegated):
    service, _, (_, _, _, _, _, room, setup) = delegated
    with setup[0].engine.begin() as conn:
        revoke_workspace_grants(conn, 'test-node', 'node.test', room, [setup[1].subject])
    with pytest.raises(OrgError):
        service.authorize('test-token', room, Actor(setup[4], setup[1].subject), 'org.read')






def test_accepted_handover_revokes_both_participants_before_first_write(handover):
    transfers, identity, _, writes, mxid, room, _, setup = handover
    service = WorkspaceDelegations(transfers.associations)
    service.grant('test-token', room, agent=setup[4], kind='organization', seconds=3600)
    operation = offer(handover)
    identity[0] = mxid(setup[2].subject)
    service.grant('test-token', room, agent=setup[4], kind='user', seconds=3600)
    transfers.change('test-token', room, 'accept', operation=operation)
    assert writes == []
    assert service.inspect('test-token', room)['grants'][0]['status'] == 'revoked'
    identity[0] = mxid(setup[1].subject)
    assert service.inspect('test-token', room)['grants'][0]['status'] == 'revoked'
    with pytest.raises(OrgError, match='HANDOVER_PENDING'):
        service.grant('test-token', room, agent=setup[4], kind='user', seconds=3600)


def test_two_valid_workspaces_do_not_share_authority_or_revocation(linked):
    import copy
    from urllib.parse import unquote
    associations, events, identity, joined, mxid, first, setup = linked
    second = '!second:node.test'
    states = {first: events, second: copy.deepcopy(events)}
    # Same natural person is manager in the first organization, ordinary in the second.
    states[second][2]['content']['users'] = {mxid(setup[2].subject): 100}
    for event in states[second]:
        event['event_id'] += '-second'
    joined[0] = [first, second]
    original = associations.verifier.transport

    def transport(path, token):
        if path.endswith('/state'):
            return copy.deepcopy(states[unquote(path.split('/')[2])])
        return original(path, token)

    associations.verifier.transport = transport
    for room, manager in [(first, setup[1]), (second, setup[2])]:
        identity[0] = mxid(manager.subject)
        preview = associations.inspect('test-token', room)
        associations.inspect('test-token', room, prepare=True, fingerprint=preview['fingerprint'])
    identity[0] = mxid(setup[1].subject)
    service = WorkspaceDelegations(associations)
    actor = Actor(setup[4], setup[1].subject)
    first_grant = service.grant('test-token', first, agent=setup[4], kind='organization', seconds=3600)
    service.authorize('test-token', first, actor, 'org.read')
    with pytest.raises(OrgError, match='FORBIDDEN'):
        service.authorize('test-token', second, actor, 'org.read')
    with pytest.raises(OrgError, match='FORBIDDEN'):
        service.grant('test-token', second, agent=setup[4], kind='organization', seconds=3600)
    second_grant = service.grant('test-token', second, agent=setup[4], kind='user', seconds=3600)
    with pytest.raises(OrgError, match='NOT_FOUND'):
        service.revoke('test-token', second, first_grant['id'])
    service.revoke('test-token', first, first_grant['id'])
    with pytest.raises(OrgError, match='FORBIDDEN'):
        service.authorize('test-token', first, actor, 'org.read')
    service.authorize('test-token', second, actor, 'org.read')
    assert service.inspect('test-token', second)['grants'] == [second_grant]
