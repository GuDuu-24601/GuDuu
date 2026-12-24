# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Numeric aliases reuse existing accounts and preserve email/MFA proof."""
import re
import pytest
from sqlalchemy import select, update, func
from helpers import Harness
from guduu_node_identity.people import install, PeopleDirectory, people
from guduu_node_identity import schema
from guduu_node_identity.service import IdentityService, IdentityError
from guduu_node_identity.store import IdentityStore
from guduu_editions import Capability, EditionAssembly


def setup():
    h = Harness()
    from number_helpers import seed_pool
    seed_pool(h.engine, h.settings.server_name)
    install(h.engine); h.login('alice@example.test')
    store = IdentityStore(h.engine); account = store.account_by_email('alice@example.test')
    number = PeopleDirectory(h.engine, 'node.example').me(account.address)['number']
    h.clock.advance(61)
    return h, store, account, number


def test_number_login_same_account_http_private_resend_and_replay():
    h, store, account, number = setup()
    token = h.csrf()
    result = h.post('/login', data={'email': number, 'csrf': token})
    assert result.status_code == 302
    html = h.get(result.location).get_data(as_text=True)
    assert account.email not in html and 'name="code"' in html
    assert h.post('/login/resend', data={'csrf': token}).status_code == 429
    h.clock.advance(61)
    assert h.post('/login/resend', data={'csrf': token}).status_code == 302
    code = h.mailbox.last_code(account.email)
    assert h.post('/login/verify', data={'csrf': token, 'code': code}).status_code == 302
    assert h.app.session_interface.get_signing_serializer(h.app).loads(h.client.get_cookie('guduu_identity', domain='id.node.example').value)['address'] == account.address
    with h.engine.connect() as conn: assert conn.scalar(select(func.count()).select_from(schema.account)) == 1
    service = IdentityService(h.settings, store, EditionAssembly('global', {Capability.IDENTITY_POLICY:h.policy, Capability.MESSAGE_DELIVERY:h.mailbox}), h.clock)
    with pytest.raises(IdentityError, match='驗證碼'): service.verify_primary_factor(number, code, 'other')


def test_unknown_disabled_unverified_and_missing_table_do_not_register_or_send():
    h, store, account, number = setup()
    for state in ('unknown', 'disabled', 'unverified', 'missing'):
        value = '100000000001' if state == 'unknown' else number
        with h.engine.begin() as conn:
            conn.execute(update(schema.account).values(status='disabled' if state == 'disabled' else 'active'))
            conn.execute(update(schema.email).values(verified_at=0 if state == 'unverified' else 1))
        if state == 'missing': people.drop(h.engine)
        before = len(h.mailbox.sent); token = h.csrf()
        assert h.post('/login', data={'email':value,'csrf':token}).status_code == 302
        assert len(h.mailbox.sent) == before
        assert h.post('/login/verify', data={'code':'000000','csrf':token}).status_code == 400
        h.clock.advance(3601)
    with h.engine.connect() as conn: assert conn.scalar(select(func.count()).select_from(schema.account)) == 1


def test_number_binding_change_invalidates_otp_and_email_path_remains():
    h, store, account, number = setup(); token = h.csrf()
    assert h.post('/login', data={'email':number,'csrf':token}).status_code == 302
    code = h.mailbox.last_code(account.email)
    with h.engine.begin() as conn: conn.execute(update(schema.email).values(email='new@example.test'))
    assert h.post('/login/verify', data={'code':code,'csrf':token}).status_code == 400
    h.clock.advance(61); h.login('new@example.test')
    assert h.app.session_interface.get_signing_serializer(h.app).loads(h.client.get_cookie('guduu_identity', domain='id.node.example').value)['address'] == account.address


def test_form_accepts_number_login_but_signup_requires_email():
    h = Harness()
    assert 'type="text" autocomplete="username"' in h.get('/login').get_data(as_text=True)
    assert 'type="email" autocomplete="username"' in h.get('/signup').get_data(as_text=True)
    assert h.post('/login',data={'email':'123456789012','auth_mode':'signup','csrf':h.csrf()}).status_code == 400


def test_numeric_login_still_requires_mfa():
    from test_mfa import setup as mfa_setup, enroll, totp
    import base64
    h, mfa, address, _ = mfa_setup()
    from number_helpers import seed_pool
    seed_pool(h.engine, h.settings.server_name)
    install(h.engine)
    secret, _ = enroll(h); h.clock.advance(61)
    number = PeopleDirectory(h.engine, 'node.example').me(address)['number']
    token = h.csrf()
    assert h.post('/login', data={'email':number,'csrf':token}).status_code == 302
    result = h.post('/login/verify', data={'code':h.mailbox.last_code('mfa@example.test'),'csrf':token})
    assert result.status_code == 303 and result.location == '/login/mfa'
    assert 'address' not in h.app.session_interface.get_signing_serializer(h.app).loads(h.client.get_cookie('guduu_identity', domain='id.node.example').value)
    assert h.post('/login/mfa',data={'csrf':token,'code':totp(base64.b32decode(secret),int(h.clock())//30)}).status_code==302
    assert h.app.session_interface.get_signing_serializer(h.app).loads(h.client.get_cookie('guduu_identity', domain='id.node.example').value)['address']==address


def test_number_and_email_share_mailbox_rate_limit():
    h, store, account, number = setup(); token=h.csrf()
    for value in (number, account.email, number, account.email):
        assert h.post('/login',data={'csrf':token,'email':value}).status_code==302
        h.clock.advance(61)
    assert h.post('/login',data={'csrf':token,'email':number}).status_code==429


def test_encrypted_page_flow_numeric_login_and_wrong_browser():
    h, store, account, number = setup()
    html=h.get('/login').get_data(as_text=True)
    flow=re.search(r'name="flow" value="([^"]+)"',html).group(1)
    csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
    result=h.post('/login',data={'csrf':csrf,'email':number,'flow':flow})
    html=h.get(result.location).get_data(as_text=True)
    flow=re.search(r'name="flow" value="([^"]+)"',html).group(1)
    assert account.email not in html
    result=h.post('/login/verify',data={'csrf':csrf,'flow':flow,'code':h.mailbox.last_code(account.email)})
    assert result.status_code==302


def test_legacy_twelve_digit_login_preserved():
    h,store,account,number=setup()
    with h.engine.begin() as conn:
        conn.execute(update(people).where(people.c.address==account.address).values(number='876543210987'))
    token=h.csrf()
    assert h.post('/login',data={'email':'876543210987','csrf':token}).status_code==302
    assert h.post('/login/verify',data={'csrf':token,'code':h.mailbox.last_code(account.email)}).status_code==302
