# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Recovery means proving the existing factor, never replacing an identity."""
import pytest
from sqlalchemy import select, update

from helpers import Harness
from guduu_editions import Capability, EditionAssembly
from guduu_node_identity.service import IdentityService, IdentityError
from guduu_node_identity.store import IdentityStore
from guduu_node_identity import schema


@pytest.fixture
def recovery():
    h = Harness()
    service = IdentityService(h.settings, IdentityStore(h.engine), EditionAssembly('global', {
        Capability.IDENTITY_POLICY: h.policy, Capability.MESSAGE_DELIVERY: h.mailbox,
    }), h.clock)
    def login(email):
        service.request_code(email, '127.0.0.1')
        return service.verify_code(email, h.mailbox.last_code(email.lower()), '127.0.0.1')
    return h, service, login


def test_new_session_proof_restores_same_address_and_keeps_original_key(recovery):
    h, service, login = recovery
    original = login('owner@example.com')
    with h.engine.connect() as conn:
        before = {table.name: conn.execute(select(table)).all() for table in (schema.account, schema.email, schema.custodial_key)}
    h.clock.advance(61)
    restored = login('OWNER@example.com')
    assert restored.address == original.address
    with h.engine.connect() as conn:
        for table in (schema.account, schema.email, schema.custodial_key):
            assert conn.execute(select(table)).all() == before[table.name]


def test_another_verified_email_does_not_replace_lost_identity(recovery):
    h, service, login = recovery
    original = login('owner@example.com')
    other = login('other@example.com')
    assert other.address != original.address
    assert service.account(original.address) == original
    with h.engine.connect() as conn:
        assert len(conn.execute(select(schema.account)).all()) == 2


def test_wrong_factor_and_replayed_code_cannot_recover(recovery):
    h, service, login = recovery
    account = login('owner@example.com')
    used = h.mailbox.last_code('owner@example.com')
    with pytest.raises(IdentityError, match='驗證碼'):
        service.verify_code('owner@example.com', used, '127.0.0.1')
    h.clock.advance(61)
    service.request_code('owner@example.com', '127.0.0.1')
    code = h.mailbox.last_code('owner@example.com')
    with pytest.raises(IdentityError):
        service.verify_code('other@example.com', code, '127.0.0.1')
    assert service.verify_code('owner@example.com', code, '127.0.0.1').address == account.address


def test_disabled_identity_is_not_recreated_or_reactivated_by_recovery(recovery):
    h, service, login = recovery
    original = login('owner@example.com')
    with h.engine.begin() as conn:
        conn.execute(update(schema.account).where(schema.account.c.address == original.address).values(status='disabled'))
    h.clock.advance(61)
    with pytest.raises(IdentityError) as error:
        login('owner@example.com')
    assert error.value.code == 'IDENTITY_ACCOUNT_DISABLED'
    assert service.account(original.address).status == 'disabled'
    with h.engine.connect() as conn:
        assert len(conn.execute(select(schema.account)).all()) == 1
