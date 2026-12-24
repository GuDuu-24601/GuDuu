# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from sqlalchemy import select, update
from guduu_node_org import Actor, OrgError
from guduu_node_org import schema as s
from guduu_node_org.service import READ


def joined(setup):
    service, owner, member, *_ = setup
    org = service.create(owner, 'Lifecycle', 'lifecycle-request-01')
    invitation = service.invite(owner, org, 1, member.subject)
    service.respond(member, org, 2, invitation, accept=True)
    return org, service.view(member, org)['member_id']


def test_leave_revokes_grants_retains_history_and_rejoin_is_new_membership(setup):
    service, owner, member, _, agent, _, clock = setup
    org, member_id = joined(setup)
    service.delegate(member, org, 3, agent, [READ], clock[0]+60)
    service.leave(member, org, 4)
    assert service.list_organizations(member) == []
    with pytest.raises(OrgError):
        service.authorize(Actor(agent, member.subject), org, READ)
    invitation = service.invite(owner, org, 5, member.subject)
    service.respond(member, org, 6, invitation, accept=True)
    assert service.view(member, org)['member_id'] != member_id
    with pytest.raises(OrgError, match='DELEGATION_REQUIRED'):
        service.authorize(Actor(agent, member.subject), org, READ)
    assert 'member.left' in [e['event'] for e in service.history(owner, org)]


def test_handover_acceptance_changes_roles_atomically_and_revokes_old_authorizations(setup):
    service, owner, member, stranger, agent, _, clock = setup
    org, member_id = joined(setup)
    service.delegate(owner, org, 3, agent, [READ], clock[0]+60)
    service.delegate(member, org, 4, agent, [READ], clock[0]+60)
    service.invite(owner, org, 5, stranger.subject)
    handover = service.offer_handover(owner, org, 6, member_id)
    assert service.view(owner, org)['role'] == 'initializer'
    with pytest.raises(OrgError, match='INITIALIZER_TRANSFER_REQUIRED'):
        service.leave(owner, org, 7)
    service.respond_handover(member, org, 7, handover, response='accept')
    assert service.view(member, org)['role'] == 'initializer'
    assert service.view(owner, org)['role'] == 'member'
    with service.engine.connect() as conn:
        assert conn.execute(select(s.organization.c.creator).where(s.organization.c.id == org)).scalar_one() == owner.subject
    assert service.invitations(stranger) == []
    for user in (owner, member):
        with pytest.raises(OrgError, match='DELEGATION_REQUIRED'):
            service.authorize(Actor(agent, user.subject), org, READ)
    with pytest.raises(OrgError, match='FORBIDDEN'):
        service.rename(owner, org, 8, 'Old admin')
    service.leave(owner, org, 8)
    service.rename(member, org, 9, 'New admin')


@pytest.mark.parametrize('response', ['decline', 'cancel'])
def test_declined_or_cancelled_handover_keeps_roles(setup, response):
    service, owner, member, *_ = setup
    org, member_id = joined(setup)
    handover = service.offer_handover(owner, org, 3, member_id)
    service.respond_handover(owner if response == 'cancel' else member, org, 4, handover, response=response)
    assert service.view(owner, org)['role'] == 'initializer'
    with pytest.raises(OrgError, match='HANDOVER_UNAVAILABLE'):
        service.respond_handover(member, org, 5, handover, response='accept')


def test_handover_expiry_wrong_recipient_and_ai_are_rejected(setup):
    service, owner, member, stranger, agent, _, clock = setup
    org, member_id = joined(setup)
    handover = service.offer_handover(owner, org, 3, member_id)
    with pytest.raises(OrgError, match='HANDOVER_UNAVAILABLE'):
        service.respond_handover(owner, org, 4, handover, response='accept')
    with pytest.raises(OrgError):
        service.respond_handover(stranger, org, 4, handover, response='accept')
    with pytest.raises(OrgError, match='DIRECT_USER_REQUIRED'):
        service.respond_handover(Actor(agent, member.subject), org, 4, handover, response='accept')
    clock[0] += 604800
    assert service.view(member, org)['handovers'][0]['status'] == 'expired'
    with pytest.raises(OrgError, match='HANDOVER_UNAVAILABLE'):
        service.respond_handover(member, org, 4, handover, response='accept')
    assert service.view(owner, org)['revision'] == 4


@pytest.mark.parametrize('operation', ['leave', 'remove', 'offer', 'accept'])
def test_existing_rights_block_local_lifecycle_without_mutation(setup, operation):
    service, owner, member, *_ = setup
    org, member_id = joined(setup)
    revision = 3
    if operation == 'accept':
        handover = service.offer_handover(owner, org, revision, member_id)
        revision += 1
    with service.engine.begin() as conn:
        conn.execute(update(s.member).where(s.member.c.id == member_id).values(revenue_rule_ref='external-rights'))
    with pytest.raises(OrgError, match='RIGHTS_REVIEW_REQUIRED'):
        if operation == 'leave': service.leave(member, org, revision)
        elif operation == 'remove': service.remove(owner, org, revision, member_id)
        elif operation == 'offer': service.offer_handover(owner, org, revision, member_id)
        else: service.respond_handover(member, org, revision, handover, response='accept')
    assert service.view(owner, org)['revision'] == revision
    assert service.view(member, org)['role'] == 'member'
    with service.engine.connect() as conn:
        assert conn.execute(select(s.member.c.revenue_rule_ref).where(s.member.c.id == member_id)).scalar_one() == 'external-rights'


def test_departing_recipient_cancels_offer_and_stale_acceptance_fails(setup):
    service, owner, member, *_ = setup
    org, member_id = joined(setup)
    handover = service.offer_handover(owner, org, 3, member_id)
    service.leave(member, org, 4)
    assert service.view(owner, org)['handovers'][0]['status'] == 'cancelled'
    with pytest.raises(OrgError):
        service.respond_handover(member, org, 4, handover, response='accept')
    assert service.view(owner, org)['role'] == 'initializer'


def test_failed_handover_receipt_rolls_back_roles_grants_and_revision(setup, monkeypatch):
    service, owner, member, _, agent, _, clock = setup
    org, member_id = joined(setup)
    service.delegate(owner, org, 3, agent, [READ], clock[0]+60)
    handover = service.offer_handover(owner, org, 4, member_id)
    def fail(*args):
        raise RuntimeError('receipt unavailable')
    monkeypatch.setattr(service, '_event', fail)
    with pytest.raises(RuntimeError, match='receipt unavailable'):
        service.respond_handover(member, org, 5, handover, response='accept')
    assert service.view(owner, org)['role'] == 'initializer'
    assert service.view(owner, org)['revision'] == 5
    assert service.view(member, org)['handovers'][0]['status'] == 'pending'
    assert service.authorize(Actor(agent, owner.subject), org, READ)


def test_handover_replay_and_stale_cancellation_cannot_reverse_acceptance(setup):
    service, owner, member, *_ = setup
    org, member_id = joined(setup)
    handover = service.offer_handover(owner, org, 3, member_id)
    service.respond_handover(member, org, 4, handover, response='accept')
    with pytest.raises(OrgError, match='REVISION_CONFLICT'):
        service.respond_handover(owner, org, 4, handover, response='cancel')
    with pytest.raises(OrgError, match='HANDOVER_UNAVAILABLE'):
        service.respond_handover(member, org, 5, handover, response='accept')
    assert service.view(member, org)['role'] == 'initializer'
