# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Review proof boundaries with synthetic identities; no external mail or runtime."""
from dataclasses import asdict, replace
import json

import pytest
from sqlalchemy import update

from helpers import Harness
from number_helpers import seed_pool
from guduu_editions import Capability, EditionAssembly
from guduu_identity import code_digest
from guduu_node_identity import schema
from guduu_node_identity.review_login import ReviewLogin, MAX_WINDOW
from guduu_node_identity.service import IdentityService, IdentityError
from guduu_node_identity.settings import SettingsError
from guduu_node_identity.store import IdentityStore
from guduu_node_identity.web import create_app

EMAIL = 'review@example.test'
CODE = '638291'  # Public fixture, never an operational credential.


def setup():
    h = Harness()
    seed_pool(h.engine, h.settings.server_name)
    h.login(EMAIL)
    h.clock.advance(61)
    store = IdentityStore(h.engine)
    account = store.account_by_email(EMAIL)
    config = ReviewLogin(EMAIL, account.address, 'a' * 32, '0' * 64, int(h.clock()), int(h.clock()) + 3600)
    config = replace(config, digest=code_digest(h.settings.code_hmac_key, config.challenge(h.settings.code_hmac_key), CODE))
    edition = EditionAssembly('global', {Capability.IDENTITY_POLICY: h.policy, Capability.MESSAGE_DELIVERY: h.mailbox})
    service = IdentityService(h.settings, store, edition, h.clock, review_login=config)
    return h, store, account, config, edition, service


def test_review_requires_request_and_is_single_use_until_new_request():
    h, store, account, config, edition, service = setup()
    before = len(h.mailbox.sent)
    with pytest.raises(IdentityError):
        service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)
    service.request_code(EMAIL, 'ip', review_context=True)
    assert len(h.mailbox.sent) == before
    assert service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True) == (account, False)
    with pytest.raises(IdentityError):
        service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)
    h.clock.advance(61)
    service.request_code(EMAIL, 'ip', review_context=True)
    assert service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True) == (account, False)


def test_review_proof_cannot_authorize_account_management_or_source_auth():
    h, _, account, _, _, service = setup()
    service.request_code(EMAIL, 'ip', review_context=True)
    for kwargs in ({}, {'source_authentication': True, 'review_context': True}):
        with pytest.raises(IdentityError):
            service.verify_primary_factor(EMAIL, CODE, 'ip', **kwargs)
    assert service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)[0] == account


def test_normal_email_proof_still_works_and_is_separate():
    h, _, account, _, _, service = setup()
    service.request_code(EMAIL, 'ip')
    normal = h.mailbox.last_code(EMAIL)
    service.request_code(EMAIL, 'ip', review_context=True)
    assert service.verify_primary_factor(EMAIL, normal, 'ip')[0] == account
    assert service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)[0] == account


@pytest.mark.parametrize('change', ['expiry', 'binding', 'disabled', 'rotation', 'digest_rotation'])
def test_existing_challenge_fails_after_policy_or_account_change(change):
    h, store, _, config, _, service = setup()
    service.request_code(EMAIL, 'ip', review_context=True)
    if change == 'expiry':
        h.clock.advance(3600)
    elif change == 'binding':
        with h.engine.begin() as conn:
            conn.execute(update(schema.email).values(email='changed@example.test'))
    elif change == 'disabled':
        with h.engine.begin() as conn:
            conn.execute(update(schema.account).values(status='disabled'))
    elif change == 'rotation':
        service.review_login = replace(config, generation='b' * 32)
    else:
        service.review_login = replace(config, digest='f' * 64)
    with pytest.raises(IdentityError):
        service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)


def test_challenge_expires_before_policy_and_failed_attempts_are_bounded():
    h, _, _, _, _, service = setup()
    service.request_code(EMAIL, 'ip', review_context=True)
    for _ in range(5):
        with pytest.raises(IdentityError):
            service.verify_primary_factor(EMAIL, '000000', 'ip', review_context=True)
    with pytest.raises(IdentityError):
        service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)
    h.clock.advance(901)
    service.request_code(EMAIL, 'ip', review_context=True)
    h.clock.advance(601)
    with pytest.raises(IdentityError):
        service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)


def test_account_rate_budget_survives_resend_and_changing_ip():
    h, _, _, _, _, service = setup()
    service.request_code(EMAIL, 'ip', review_context=True)
    for i in range(10):
        with pytest.raises(IdentityError):
            service.verify_primary_factor(EMAIL, '000000', str(i), review_context=True)
    h.clock.advance(61)
    service.request_code(EMAIL, 'another', review_context=True)
    with pytest.raises(IdentityError) as error:
        service.verify_primary_factor(EMAIL, CODE, 'another', review_context=True)
    assert error.value.code == 'IDENTITY_RATE_LIMITED'


def test_long_window_budget_cannot_be_reset_by_waiting_out_short_window():
    h, _, _, config, _, service = setup()
    service.review_login = replace(config, expires_at=config.starts_at + MAX_WINDOW)
    service.request_code(EMAIL, 'ip', review_context=True)
    for batch in range(3):
        for attempt in range(10):
            with pytest.raises(IdentityError):
                service.verify_primary_factor(EMAIL, '000000', f'{batch}-{attempt}', review_context=True)
        h.clock.advance(901)
    with pytest.raises(IdentityError) as error:
        service.verify_primary_factor(EMAIL, CODE, 'new-ip', review_context=True)
    assert error.value.code == 'IDENTITY_RATE_LIMITED'


def test_wrong_identity_never_uses_review_proof_or_registers_from_it():
    h, store, _, config, _, service = setup()
    service.review_login = replace(config, address='not-the-same-address')
    before = len(h.mailbox.sent)
    service.request_code(EMAIL, 'ip', review_context=True)
    assert len(h.mailbox.sent) == before + 1
    with pytest.raises(IdentityError):
        service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)
    service.request_code('other@example.test', 'ip', review_context=True)
    with pytest.raises(IdentityError):
        service.verify_primary_factor('other@example.test', CODE, 'ip', review_context=True)
    assert store.account_by_email('other@example.test') is None


def test_http_login_csrf_and_normal_route_remain_required():
    h, _, account, config, edition, _ = setup()
    h.app = create_app(h.settings, h.engine, edition, clock=h.clock, review_login=config)
    h.client = h.app.test_client()
    token = h.csrf()
    assert h.post('/login', data={'email': EMAIL}).status_code == 400
    assert h.post('/login', data={'email': EMAIL, 'csrf': token}).status_code == 302
    assert h.post('/login/verify', data={'code': CODE, 'csrf': token}).status_code == 302
    cookie = h.client.get_cookie('guduu_identity', domain='id.node.example')
    assert h.app.session_interface.get_signing_serializer(h.app).loads(cookie.value)['address'] == account.address


def test_review_factor_preserves_required_mfa():
    from test_mfa import setup as mfa_setup, enroll
    h, _, address, edition = mfa_setup()
    enroll(h)
    h.clock.advance(61)
    config = ReviewLogin('mfa@example.test', address, 'a' * 32, '0' * 64, int(h.clock()), int(h.clock()) + 3600)
    config = replace(config, digest=code_digest(h.settings.code_hmac_key, config.challenge(h.settings.code_hmac_key), CODE))
    h.app = create_app(h.settings, h.engine, edition, clock=h.clock, review_login=config)
    h.client = h.app.test_client()
    token = h.csrf()
    assert h.post('/login', data={'email': config.email, 'csrf': token}).status_code == 302
    response = h.post('/login/verify', data={'code': CODE, 'csrf': token})
    assert response.status_code == 303 and response.location == '/login/mfa'
    cookie = h.client.get_cookie('guduu_identity', domain='id.node.example')
    assert 'address' not in h.app.session_interface.get_signing_serializer(h.app).loads(cookie.value)


def test_new_operator_privileges_invalidate_pending_review_challenge():
    h, _, _, _, _, service = setup()
    service.request_code(EMAIL, 'ip', review_context=True)
    service.review_allowed = lambda account: False
    with pytest.raises(IdentityError):
        service.verify_primary_factor(EMAIL, CODE, 'ip', review_context=True)


def test_bootstrap_administrator_never_receives_review_factor():
    from test_admin_bootstrap import configure
    h, _, _, config, edition, _ = setup()
    bootstrap, trust = configure(h, EMAIL)
    h.app = create_app(h.settings, h.engine, edition, clock=h.clock, review_login=config, trust_management=trust)
    h.client = h.app.test_client()
    token = h.csrf(); before = len(h.mailbox.sent)
    assert h.post('/login', data={'email': EMAIL, 'csrf': token}).status_code == 302
    assert len(h.mailbox.sent) == before + 1
    assert h.post('/login/verify', data={'code': CODE, 'csrf': token}).status_code == 400
    assert bootstrap.address() is None


@pytest.mark.parametrize('invalid', ['window', 'digest', 'email', 'unknown', 'permissions'])
def test_config_rejects_invalid_or_world_readable_file(tmp_path, invalid):
    _, _, _, config, _, _ = setup()
    data = asdict(config)
    if invalid == 'window': data['expires_at'] = data['starts_at'] + MAX_WINDOW + 1
    if invalid == 'digest': data['digest'] = CODE
    if invalid == 'email': data['email'] = 'invalid'
    if invalid == 'unknown': data['code'] = CODE
    path = tmp_path / 'review.json'
    path.write_text(json.dumps(data)); path.chmod(0o644 if invalid == 'permissions' else 0o600)
    with pytest.raises(SettingsError): ReviewLogin.load(str(path))
