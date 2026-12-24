# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic HTTP acceptance for first administrator nomination and recovery."""
import base64
import pytest
from sqlalchemy import select
from helpers import Harness
from guduu_editions import Capability, EditionAssembly
from guduu_node_identity.admin_bootstrap import AdminBootstrap, install, nomination
from guduu_node_identity.federation_store import install_schema as install_federation
from guduu_node_identity.federation_config import Federation
from guduu_node_identity.trust_management import TrustManagement, install_schema as install_trust
from guduu_node_identity.store import IdentityStore
from guduu_node_identity.web import create_app

EMAIL = 'operator@example.test'


def configure(h, email=EMAIL):
    from guduu_node_identity.mfa import install_schema as install_mfa
    install_mfa(h.engine)
    install_federation(h.engine); install_trust(h.engine); install(h.engine, email)
    bootstrap = AdminBootstrap(h.engine, email, h.settings.server_name)
    trust = TrustManagement(h.engine, Federation(), [], bootstrap=bootstrap)
    edition = EditionAssembly('global', {Capability.IDENTITY_POLICY:h.policy, Capability.MESSAGE_DELIVERY:h.mailbox})
    h.app = create_app(h.settings, h.engine, edition, h.clock, trust_management=trust, mfa_enrollment=True)
    h.client = h.app.test_client()
    return bootstrap, trust


@pytest.mark.parametrize('existing', [False, True])
def test_verified_new_and_existing_accounts_restart_and_duplicate(existing):
    h = Harness()
    if existing: h.login(EMAIL); h.clock.advance(61)
    before = IdentityStore(h.engine).account_by_email(EMAIL)
    bootstrap, trust = configure(h)
    assert not trust.operators
    assert EMAIL not in h.get('/node-admin/setup').text
    h.login('ordinary@example.test')
    assert not trust.operators
    assert h.get('/node-admin/trust').status_code == 403
    h.client = h.app.test_client()
    token = h.csrf()
    h.post('/login', data={'csrf':token, 'email':EMAIL})
    assert h.post('/login/verify', data={'csrf':token, 'code':'wrong'}).status_code == 400
    assert bootstrap.address() is None
    assert h.post('/login/verify', data={'csrf':token, 'code':h.mailbox.last_code(EMAIL)}).status_code == 302
    address = IdentityStore(h.engine).account_by_email(EMAIL).address
    assert not before or before.address == address
    assert trust.operators == {address}
    assert h.get('/node-admin/trust').status_code == 200
    assert 'Email verified' in h.get('/node-admin/setup').text
    boot2, trust2 = configure(h)
    assert boot2.address() == address
    h.clock.advance(61); h.login(EMAIL)
    with h.engine.connect() as conn:
        assert len(conn.execute(select(nomination)).all()) == 1
    assert trust2.operators == {address}


def test_reject_overwrite_existing_operators_and_nomination():
    h = Harness(); bootstrap, _ = configure(h)
    with pytest.raises(ValueError): install(h.engine, 'different@example.test')
    with pytest.raises(ValueError): install(h.engine, EMAIL, ['existing'])
    with pytest.raises(ValueError): AdminBootstrap(h.engine, 'different@example.test', h.settings.server_name)
    h.login('ordinary@example.test')
    address = IdentityStore(h.engine).account_by_email('ordinary@example.test').address
    assert not bootstrap.claim(address, EMAIL, int(h.clock()))
    assert not bootstrap.address()


def test_mfa_must_complete_before_claim():
    from test_mfa import setup, enroll, primary
    from guduu_node_identity.mfa import totp
    h, mfa, address, _ = setup()
    secret, _ = enroll(h)
    bootstrap, trust = configure(h, 'mfa@example.test')
    token = primary(h)
    assert not bootstrap.address()
    assert h.get('/node-admin/trust').status_code == 303
    assert h.post('/login/mfa', data={'csrf':token, 'code':'bad'}).status_code == 400
    assert not bootstrap.address()
    assert h.post('/login/mfa', data={'csrf':token, 'code':totp(base64.b32decode(secret),int(h.clock())//30)}).status_code == 302
    assert bootstrap.address() == address
    assert h.get('/node-admin/trust').status_code == 200


def test_social_same_email_does_not_claim_or_merge_local_account():
    from test_social_login import Adapter, start, finish
    from guduu_node_identity.social_login import SocialLogin, install_schema as install_social, configs
    from sqlalchemy import update
    h = Harness()
    h.login(EMAIL)
    original = IdentityStore(h.engine).account_by_email(EMAIL).address
    bootstrap, trust = configure(h)
    class SameEmail(Adapter):
        def exchange(self, *args):
            return {'issuer':'https://provider.example','subject':'new-external','email':EMAIL}
    install_social(h.engine)
    social = SocialLogin(h.engine, h.settings, SameEmail())
    social.save('google',0,dict(client_id='fixture',secret='fixture-secret-not-real',team_id='',key_id=''),original,int(h.clock()),IdentityStore(h.engine))
    with h.engine.begin() as conn: conn.execute(update(configs).values(tested=True))
    social.enable('google',1,True)
    edition = EditionAssembly('global', {Capability.IDENTITY_POLICY:h.policy, Capability.MESSAGE_DELIVERY:h.mailbox})
    h.app = create_app(h.settings,h.engine,edition,h.clock,trust_management=trust,social_login=social)
    h.client = h.app.test_client()
    finish(h,start(h))
    assert bootstrap.address() is None
    assert IdentityStore(h.engine).account_by_email(EMAIL).address == original
    assert h.get('/node-admin/trust').status_code != 200
