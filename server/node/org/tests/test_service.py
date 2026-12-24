# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine
from guduu_node_org import Actor, OrganizationService, OrgError
from guduu_node_org.service import READ, RENAME, INVITE, REMOVE


def org(setup, name="Example"):
    service, owner, *_ = setup
    return service.create(owner, name, "create-request-0001")


def join(setup, org_id):
    service, owner, member, *_ = setup
    rev = service.view(owner, org_id)["revision"]
    invitation = service.invite(owner, org_id, rev, member.subject)
    service.respond(member, org_id, rev + 1, invitation, accept=True)
    return next(m for m in service.view(owner, org_id)["members"] if m["subject"] == member.subject and m["status"] == "active")


def code(expected, call):
    with pytest.raises(OrgError) as exc:
        call()
    assert exc.value.code == expected


def test_create_is_idempotent_and_never_grants_economic_rights(setup):
    service, owner, *_ = setup
    org_id = org(setup)
    assert org(setup) == org_id
    view = service.view(owner, org_id)
    assert view["status"] == "setup"
    assert len(view["members"]) == 1
    assert view["members"][0]["role"] == "initializer"
    assert view["members"][0]["voting_rule_ref"] is None
    assert view["members"][0]["revenue_rule_ref"] is None
    assert len(service.history(owner, org_id)) == 1
    code("REQUEST_REUSED", lambda: org(setup, "Different"))


def test_invitation_is_not_membership_and_only_target_can_accept(setup):
    service, owner, member, stranger, *_ = setup
    org_id = org(setup)
    invitation = service.invite(owner, org_id, 1, member.subject)
    assert not service.list_organizations(member)
    code("FORBIDDEN", lambda: service.view(member, org_id))
    code("INVITATION_UNAVAILABLE", lambda: service.respond(stranger, org_id, 2, invitation, accept=True))
    assert service.view(owner, org_id)["revision"] == 2
    service.respond(member, org_id, 2, invitation, accept=True)
    assert len(service.view(member, org_id)["members"]) == 2
    assert not service.invitations(member)
    code("REVISION_CONFLICT", lambda: service.respond(member, org_id, 2, invitation, accept=True))
    assert len(service.history(owner, org_id)) == 3


def test_decline_and_expiration_do_not_join(setup):
    service, owner, member, _, _, _, clock = setup
    org_id = org(setup)
    invitation = service.invite(owner, org_id, 1, member.subject)
    service.respond(member, org_id, 2, invitation, accept=False)
    assert not service.list_organizations(member)
    invitation = service.invite(owner, org_id, 3, member.subject)
    clock[0] += 604800
    assert not service.invitations(member)
    code("INVITATION_UNAVAILABLE", lambda: service.respond(member, org_id, 4, invitation, accept=True))


def test_member_cannot_manage_or_delegate_management(setup):
    service, owner, member, stranger, agent, _, clock = setup
    org_id = org(setup)
    join(setup, org_id)
    for operation in (RENAME, INVITE, REMOVE, "*", "org.vote", "revenue.pay"):
        code("FORBIDDEN", lambda: service.authorize(member, org_id, operation))
    code("FORBIDDEN", lambda: service.delegate(member, org_id, 3, agent, [INVITE], clock[0]+100))
    code("FORBIDDEN", lambda: service.rename(member, org_id, 3, "Hacked"))
    code("FORBIDDEN", lambda: service.invite(member, org_id, 3, stranger.subject))
    assert service.view(owner, org_id)["revision"] == 3


def test_ai_needs_exact_grant_and_cannot_redelegate(setup):
    service, owner, member, _, agent, _, clock = setup
    org_id = org(setup)
    join(setup, org_id)
    proxy = Actor(agent, member.subject)
    code("DELEGATION_REQUIRED", lambda: service.view(proxy, org_id))
    grant = service.delegate(member, org_id, 3, agent, [READ], clock[0]+60)
    assert service.view(proxy, org_id)["name"] == "Example"
    code("FORBIDDEN", lambda: service.rename(proxy, org_id, 4, "Forbidden"))
    code("DIRECT_USER_REQUIRED", lambda: service.delegate(proxy, org_id, 4, agent, [READ], clock[0]+50))
    code("DIRECT_USER_REQUIRED", lambda: service.create(proxy, "New", "another-request-01"))
    service.revoke(member, org_id, 4, grant)
    code("DELEGATION_REQUIRED", lambda: service.view(proxy, org_id))


def test_ai_direct_identity_is_not_an_independent_user(setup):
    service, owner, member, _, agent, *_ = setup
    org_id = org(setup)
    code("DELEGATION_REQUIRED", lambda: service.create(Actor(agent), "New", "another-request-01"))
    code("INVALID_DELEGATION_IDENTITY", lambda: service.view(Actor(owner.subject, member.subject), org_id))


def test_initializer_can_delegate_specific_operation_and_audit_both_identities(setup):
    service, owner, _, _, agent, _, clock = setup
    org_id = org(setup)
    service.delegate(owner, org_id, 1, agent, [RENAME], clock[0]+60)
    service.rename(Actor(agent, owner.subject), org_id, 2, "Renamed by agent")
    assert service.view(owner, org_id)["name"] == "Renamed by agent"
    last = service.history(owner, org_id)[-1]
    assert last["actor"] == agent and last["acting_for"] == owner.subject
    code("DELEGATION_REQUIRED", lambda: service.view(Actor(agent, owner.subject), org_id))


def test_expiry_and_disabled_user_or_agent_block_delegation(setup):
    service, owner, member, _, agent, identities, clock = setup
    org_id = org(setup)
    join(setup, org_id)
    service.delegate(member, org_id, 3, agent, [READ], clock[0]+60)
    proxy = Actor(agent, member.subject)
    identities[member.subject] = None
    code("IDENTITY_UNAVAILABLE", lambda: service.view(proxy, org_id))
    identities[member.subject] = "person"
    identities[agent] = None
    code("IDENTITY_UNAVAILABLE", lambda: service.view(proxy, org_id))
    identities[agent] = "ai"
    clock[0] += 60
    code("DELEGATION_REQUIRED", lambda: service.view(proxy, org_id))


def test_removal_revokes_old_membership_grants_even_after_rejoin(setup):
    service, owner, member, _, agent, _, clock = setup
    org_id = org(setup)
    membership = join(setup, org_id)
    service.delegate(member, org_id, 3, agent, [READ], clock[0]+60)
    service.remove(owner, org_id, 4, membership["id"])
    code("FORBIDDEN", lambda: service.view(member, org_id))
    code("FORBIDDEN", lambda: service.view(Actor(agent, member.subject), org_id))
    new_membership = join(setup, org_id)
    assert membership["id"] != new_membership["id"]
    code("DELEGATION_REQUIRED", lambda: service.view(Actor(agent, member.subject), org_id))
    assert service.view(member, org_id)["delegations"] == []


def test_initializer_cannot_be_removed(setup):
    service, owner, *_ = setup
    org_id = org(setup)
    member_id = service.view(owner, org_id)["members"][0]["id"]
    code("INITIALIZER_TRANSFER_REQUIRED", lambda: service.remove(owner, org_id, 1, member_id))
    assert service.view(owner, org_id)["revision"] == 1


def test_org_and_namespace_isolation(setup):
    service, owner, member, stranger, agent, identities, clock = setup
    one = org(setup)
    two = service.create(stranger, "Other", "create-request-0002")
    code("FORBIDDEN", lambda: service.view(owner, two))
    code("FORBIDDEN", lambda: service.history(stranger, one))
    other = OrganizationService(service.engine, namespace="other-oem", subject_kind=identities.get)
    code("NOT_FOUND", lambda: other.view(owner, one))
    assert other.list_organizations(owner) == []
    service.delegate(owner, one, 1, agent, [READ], clock[0]+60)
    code("FORBIDDEN", lambda: service.view(Actor(agent, owner.subject), two))


def test_old_revision_rejected_and_audit_failure_rolls_back(setup, monkeypatch):
    service, owner, *_ = setup
    org_id = org(setup)
    service.rename(owner, org_id, 1, "Current")
    code("REVISION_CONFLICT", lambda: service.rename(owner, org_id, 1, "Stale"))
    with monkeypatch.context() as patch:
        def fail(*args):
            raise RuntimeError("audit unavailable")
        patch.setattr(service, "_event", fail)
        with pytest.raises(RuntimeError):
            service.rename(owner, org_id, 2, "Must roll back")
    assert service.view(owner, org_id)["name"] == "Current"
    assert service.view(owner, org_id)["revision"] == 2
    assert len(service.history(owner, org_id)) == 2


def test_parallel_writes_only_one_commits(setup):
    service, owner, *_ = setup
    org_id = org(setup)
    def run(name):
        try:
            service.rename(owner, org_id, 1, name)
            return "ok"
        except OrgError as error:
            return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ["First", "Second"]))
    assert sorted(results) == ["REVISION_CONFLICT", "ok"]
    assert len(service.history(owner, org_id)) == 2


def test_parallel_creation_one_org(setup):
    service, owner, *_ = setup
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: org(setup), range(2)))
    assert results[0] == results[1]
    assert len(service.list_organizations(owner)) == 1


def test_restart_preserves_membership_grants_and_history(setup):
    service, owner, member, _, agent, identities, clock = setup
    org_id = org(setup)
    join(setup, org_id)
    service.delegate(member, org_id, 3, agent, [READ], clock[0]+60)
    engine = create_engine(service.engine.url)
    restarted = OrganizationService(engine, namespace=service.namespace, subject_kind=identities.get, clock=lambda: clock[0])
    assert restarted.view(Actor(agent, member.subject), org_id)["name"] == "Example"
    assert len(restarted.history(owner, org_id)) == 4
    engine.dispose()


def test_schema_must_be_explicitly_installed(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with pytest.raises(RuntimeError, match="schema missing"):
        OrganizationService(engine, namespace="test", subject_kind=lambda _: "person")
    engine.dispose()


@pytest.mark.parametrize("bad_name", ["", "  ", "x"*81, "a\nb", None, 123])
def test_invalid_name_rejected(setup, bad_name):
    service, owner, *_ = setup
    code("INVALID_TEXT", lambda: org(setup, bad_name))
    assert service.list_organizations(owner) == []


@pytest.mark.parametrize("ops", [["*"], [READ, READ], [], "org.read", [None]])
def test_bad_grants_rejected(setup, ops):
    service, owner, _, _, agent, _, clock = setup
    org_id = org(setup)
    with pytest.raises(OrgError):
        service.delegate(owner, org_id, 1, agent, ops, clock[0]+60)
    assert service.view(owner, org_id)["revision"] == 1


def test_declared_human_cannot_receive_ai_grant(setup):
    service, owner, member, _, _, _, clock = setup
    org_id = org(setup)
    code("AI_IDENTITY_REQUIRED", lambda: service.delegate(owner, org_id, 1, member.subject, [READ], clock[0]+60))
