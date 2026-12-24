# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from guduu_node_org import Actor, OrgError
from guduu_node_org.service import READ, INVITE


def test_withdrawn_invitation_cannot_be_accepted_and_preserves_history(setup):
    service, owner, member, *_ = setup
    org = service.create(owner, "Lifecycle", "lifecycle-request-01")
    invitation = service.invite(owner, org, 1, member.subject)
    service.cancel_invitation(owner, org, 2, invitation)
    assert service.invitations(member) == []
    assert service.view(owner, org)["sent_invitations"][0]["status"] == "cancelled"
    with pytest.raises(OrgError, match="INVITATION_UNAVAILABLE"):
        service.respond(member, org, 3, invitation, accept=True)
    assert service.view(owner, org)["revision"] == 3
    assert [row["event"] for row in service.history(owner, org)] == [
        "organization.created", "member.invited", "invitation.cancelled",
    ]
    replacement = service.invite(owner, org, 3, member.subject)
    assert replacement != invitation


def test_withdraw_requires_current_human_administrator(setup):
    service, owner, member, stranger, agent, _, clock = setup
    org = service.create(owner, "Lifecycle", "lifecycle-request-01")
    invitation = service.invite(owner, org, 1, member.subject)
    with pytest.raises(OrgError, match="FORBIDDEN"):
        service.cancel_invitation(stranger, org, 2, invitation)
    service.delegate(owner, org, 2, agent, [READ, INVITE], clock[0]+60)
    with pytest.raises(OrgError, match="DIRECT_USER_REQUIRED"):
        service.cancel_invitation(Actor(agent, owner.subject), org, 3, invitation)
    assert service.view(Actor(agent, owner.subject), org)["sent_invitations"] == []
    service.respond(member, org, 3, invitation, accept=True)
    assert service.view(member, org)["sent_invitations"] == []
    with pytest.raises(OrgError, match="INVITATION_UNAVAILABLE"):
        service.cancel_invitation(owner, org, 4, invitation)


def test_expired_invitation_has_no_active_withdraw_button_state(setup):
    service, owner, member, _, _, _, clock = setup
    org = service.create(owner, "Lifecycle", "lifecycle-request-01")
    invitation = service.invite(owner, org, 1, member.subject)
    clock[0] += 604800
    assert service.view(owner, org)["sent_invitations"][0]["status"] == "expired"
    with pytest.raises(OrgError, match="INVITATION_UNAVAILABLE"):
        service.cancel_invitation(owner, org, 2, invitation)
