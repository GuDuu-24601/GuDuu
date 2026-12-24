# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real HTTP and database checks using synthetic accounts and synthetic secrets."""
import base64
import re

import pytest
from sqlalchemy import select, update

from helpers import Harness, ISSUER
from guduu_node_identity.mfa import Mfa, challenges, factors, install_schema, recovery, totp
from guduu_node_identity.service import IdentityError, IdentityService
from guduu_node_identity.store import IdentityStore
from guduu_node_identity.web import create_app
from guduu_editions import Capability, EditionAssembly


def setup():
    h = Harness()
    install_schema(h.engine)
    edition = EditionAssembly('global', {Capability.IDENTITY_POLICY: h.policy, Capability.MESSAGE_DELIVERY: h.mailbox})
    h.app = create_app(h.settings, h.engine, edition, clock=h.clock, mfa_enrollment=True)
    h.client = h.app.test_client()
    original_post = h.post
    def post(path, **kwargs):
        if path in ('/login/mfa', '/account/mfa/confirm'):
            cookie = h.client.get_cookie('guduu_identity', domain='id.node.example')
            content = h.app.session_interface.get_signing_serializer(h.app).loads(cookie.value)
            kwargs.setdefault('data', {}).setdefault('challenge', content.get('mfa_pending' if path == '/login/mfa' else 'mfa_enrollment', ''))
        return original_post(path, **kwargs)
    h.post = post
    h.login('mfa@example.test')
    store = IdentityStore(h.engine)
    address = store.account_by_email('mfa@example.test').address
    return h, Mfa(h.engine, h.settings), address, edition


def csrf(h, path='/account/mfa'):
    html = h.get(path).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def begin(h):
    h.clock.advance(61)
    token = csrf(h)
    assert h.post('/account/mfa/code', data={'csrf':token}).status_code == 200
    response = h.post('/account/mfa/enroll', data={'csrf':token, 'email_code':h.mailbox.last_code('mfa@example.test')})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    secret = re.search(r'<code class="auth-address">([A-Z2-7]+)</code>', html).group(1)
    codes = re.findall(r'\b[a-f0-9]{20}\b', html)
    assert len(codes) == 8
    return token, secret, codes


def enroll(h):
    token, secret, codes = begin(h)
    response = h.post('/account/mfa/confirm', data={'csrf':token, 'saved':'yes', 'code':totp(base64.b32decode(secret), int(h.clock())//30)})
    assert response.status_code == 303
    return secret, codes


def primary(h):
    h.clock.advance(61)
    token = h.csrf()
    assert h.post('/login', data={'csrf':token, 'email':'mfa@example.test'}).status_code == 302
    response = h.post('/login/verify', data={'csrf':token, 'code':h.mailbox.last_code('mfa@example.test')})
    assert response.status_code == 303
    assert response.location == '/login/mfa'
    return token


def test_rfc6238_sha1_vectors():
    secret = b'12345678901234567890'
    for now, expected in [(59,'287082'), (1111111109,'081804'), (1111111111,'050471'), (1234567890,'005924'), (2000000000,'279037'), (20000000000,'353130')]:
        assert totp(secret, now//30) == expected


def test_email_alone_cannot_authenticate_or_issue_oauth_and_factor_finishes_login():
    h, mfa, address, _ = setup()
    secret, _ = enroll(h)
    token = primary(h)
    assert h.get('/').location == '/login'
    _, challenge = h.pkce()
    assert '/login?' in h.get(h.authorize_url(challenge)).location
    assert h.post('/login/mfa', data={'csrf':token, 'code':'000000'}).status_code == 400
    response = h.post('/login/mfa', data={'csrf':token, 'code':totp(base64.b32decode(secret),int(h.clock())//30)})
    assert response.status_code == 302
    assert h.get('/').status_code == 200
    code, verifier, _ = h.authorize_code('mfa@example.test')
    assert h.exchange(code, verifier).status_code == 200


def test_recovery_once_and_replayed_browser_challenge_rejected():
    h, mfa, address, _ = setup()
    _, codes = enroll(h)
    token = primary(h)
    cookie = h.client.get_cookie('guduu_identity', domain='id.node.example')
    assert h.post('/login/mfa', data={'csrf':token, 'code':codes[0]}).status_code == 302
    attacker = h.app.test_client()
    attacker.set_cookie('guduu_identity', cookie.value, domain='id.node.example')
    assert attacker.post('/login/mfa', base_url=ISSUER, data={'csrf':token,'code':codes[1]}).status_code == 400
    token = primary(h)
    assert h.post('/login/mfa', data={'csrf':token,'code':codes[0]}).status_code == 400
    assert h.post('/login/mfa', data={'csrf':token,'code':codes[1]}).status_code == 302


def test_totp_replay_across_two_challenges_rejected():
    h, mfa, address, _ = setup()
    secret, _ = enroll(h)
    h.clock.advance(31)
    first, _ = mfa.challenge(address, 'browser-a', int(h.clock()))
    second, _ = mfa.challenge(address, 'browser-b', int(h.clock()))
    code = totp(base64.b32decode(secret),int(h.clock())//30)
    assert mfa.verify(first, 'browser-a', code, int(h.clock()))[0] == address
    with pytest.raises(IdentityError):
        mfa.verify(second, 'browser-b', code, int(h.clock()))


def test_browser_binding_expiry_and_rate_limit_are_enforced():
    h, mfa, address, _ = setup()
    _, codes = enroll(h)
    token, _ = mfa.challenge(address, 'browser', int(h.clock()))
    with pytest.raises(IdentityError): mfa.verify(token,'other',codes[0],int(h.clock()))
    h.clock.advance(301)
    with pytest.raises(IdentityError): mfa.verify(token,'browser',codes[0],int(h.clock()))
    h.clock.advance(600)
    token, _ = mfa.challenge(address, 'browser', int(h.clock()))
    for _ in range(10):
        with pytest.raises(IdentityError): mfa.verify(token,'browser','not-a-code',int(h.clock()))
    with pytest.raises(IdentityError): mfa.verify(token,'browser',codes[0],int(h.clock()))


def test_old_session_is_rejected_and_enrollment_flag_cannot_disable_login_enforcement():
    h, mfa, address, edition = setup()
    old_cookie = h.client.get_cookie('guduu_identity', domain='id.node.example')
    _, codes = enroll(h)
    app = create_app(h.settings,h.engine,edition,clock=h.clock,mfa_enrollment=False)
    other = app.test_client()
    other.set_cookie('guduu_identity', old_cookie.value, domain='id.node.example')
    assert other.get('/', base_url=ISSUER).location == '/login'
    h.app, h.client = app, other
    token = primary(h)
    assert h.post('/login/mfa',data={'csrf':token,'code':codes[0]}).status_code == 302
    assert h.get('/account/mfa').status_code == 403


def test_service_legacy_verify_cannot_bypass_mfa():
    h, mfa, address, edition = setup()
    enroll(h)
    h.clock.advance(61)
    service = IdentityService(h.settings,IdentityStore(h.engine),edition,h.clock)
    service.request_code('mfa@example.test','test')
    with pytest.raises(IdentityError, match='mfa.required'):
        service.verify_code('mfa@example.test',h.mailbox.last_code('mfa@example.test'),'test')


def test_disable_requires_both_factors_and_changes_generation():
    h, mfa, address, _ = setup()
    _, codes = enroll(h)
    old_cookie = h.client.get_cookie('guduu_identity', domain='id.node.example')
    h.clock.advance(61)
    token = csrf(h)
    h.post('/account/mfa/code',data={'csrf':token})
    assert h.post('/account/mfa/disable',data={'csrf':token,'email_code':h.mailbox.last_code('mfa@example.test'),'code':codes[0]}).status_code == 303
    assert mfa.state(address) == (2,False)
    h.client.set_cookie('guduu_identity',old_cookie.value,domain='id.node.example')
    assert h.get('/').location == '/login'
    with h.engine.connect() as conn:
        assert not conn.execute(select(recovery)).first()
        assert conn.execute(select(factors.c.secret)).scalar_one() == b''


def test_csrf_saved_confirmation_and_encrypted_at_rest():
    h, mfa, address, _ = setup()
    token, secret, codes = begin(h)
    code = totp(base64.b32decode(secret),int(h.clock())//30)
    assert h.post('/account/mfa/confirm',data={'csrf':'bad','saved':'yes','code':code}).status_code == 400
    assert h.post('/account/mfa/confirm',data={'csrf':token,'code':code}).status_code == 400
    assert mfa.state(address) == (0,False)
    with h.engine.connect() as conn:
        payload = conn.execute(select(challenges.c.payload)).scalar_one()
        assert secret.encode() not in payload and all(c.encode() not in payload for c in codes)
    assert h.post('/account/mfa/confirm',data={'csrf':token,'saved':'yes','code':code}).status_code == 303
    with h.engine.connect() as conn:
        assert secret.encode() not in conn.execute(select(factors.c.secret)).scalar_one()
        assert all(c not in conn.execute(select(recovery.c.digest)).scalars().all() for c in codes)


def test_disabled_account_cannot_finish_pending_challenge():
    from guduu_node_identity.schema import account
    h, mfa, address, _ = setup()
    _, codes = enroll(h)
    token = primary(h)
    with h.engine.begin() as conn:
        conn.execute(update(account).where(account.c.address == address).values(status='disabled'))
    assert h.post('/login/mfa',data={'csrf':token,'code':codes[0]}).status_code == 403
    assert h.get('/').location == '/login'


def test_schema_missing_partial_and_bad_key_fail_closed():
    from guduu_node_identity.schema import SchemaError
    from helpers import make_settings
    h = Harness()
    edition = EditionAssembly('global',{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox})
    with pytest.raises(SchemaError): create_app(h.settings,h.engine,edition,mfa_enrollment=True)
    factors.create(h.engine)
    with pytest.raises(SchemaError): create_app(h.settings,h.engine,edition)
    h, mfa, address, _ = setup()
    secret, _ = enroll(h)
    h.clock.advance(31)
    token, _ = mfa.challenge(address,'browser',int(h.clock()))
    wrong = Mfa(h.engine,make_settings())
    with pytest.raises(IdentityError,match='mfa.unavailable'):
        wrong.verify(token,'browser',totp(base64.b32decode(secret),int(h.clock())//30),int(h.clock()))


def test_old_enrollment_and_non_ascii_codes_fail_without_enabling():
    h, mfa, address, _ = setup()
    token, payload = mfa.challenge(address,'browser',int(h.clock()),purpose='enroll')
    with pytest.raises(IdentityError): mfa.verify(token,'browser','１２３４５６',int(h.clock()),purpose='enroll',address=address)
    mfa.challenge(address,'browser',int(h.clock()),purpose='enroll')
    with pytest.raises(IdentityError): mfa.verify(token,'browser',totp(base64.b32decode(payload['secret']),int(h.clock())//30),int(h.clock()),purpose='enroll',address=address)
    assert mfa.state(address) == (0,False)


def test_public_capability_and_private_pages_have_no_store():
    h, mfa, address, _ = setup()
    response=h.get('/.well-known/openid-configuration')
    assert response.json['guduu_mfa_management_uri']==ISSUER+'/account/mfa'
    assert response.headers['Access-Control-Allow-Origin']=='*'
    for path in ['/account/mfa','/']:
        result=h.get(path)
        assert result.headers['Cache-Control']=='no-store'
        assert 'Access-Control-Allow-Origin' not in result.headers


def test_parallel_recovery_only_one_challenge_completes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy import create_engine
    from helpers import make_settings
    engine=create_engine('sqlite:///'+str(tmp_path/'mfa.sqlite'),connect_args={'timeout':10})
    install_schema(engine)
    mfa=Mfa(engine,make_settings())
    token,payload=mfa.challenge('synthetic-account','browser',1800000000,purpose='enroll')
    mfa.verify(token,'browser',totp(base64.b32decode(payload['secret']),1800000000//30),1800000000,purpose='enroll')
    tokens=[mfa.challenge('synthetic-account','browser',1800000061)[0] for _ in range(2)]
    def attempt(token):
        try:
            mfa.verify(token,'browser',payload['codes'][0],1800000061)
            return True
        except IdentityError: return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt,tokens)) == [False,True]
    engine.dispose()


def test_setup_download_requires_owner_binding_and_stops_after_activation():
    h, mfa, address, _ = setup()
    token, secret, codes = begin(h)
    cookie=h.client.get_cookie('guduu_identity',domain='id.node.example')
    content=h.app.session_interface.get_signing_serializer(h.app).loads(cookie.value)
    data={'csrf':token,'challenge':content['mfa_enrollment']}
    response=h.post('/account/mfa/recovery-download',data=data)
    assert response.status_code==200 and codes[0] in response.text
    assert response.headers['Cache-Control']=='no-store'
    assert 'attachment' in response.headers['Content-Disposition']
    assert h.post('/account/mfa/recovery-download',data={**data,'challenge':'other'}).status_code==400
    invalid=h.post('/account/mfa/confirm',data={'csrf':token,'saved':'yes','code':'bad'})
    assert invalid.status_code==400 and 'name="code"' in invalid.text
    assert h.post('/account/mfa/confirm',data={'csrf':token,'saved':'yes','code':totp(base64.b32decode(secret),int(h.clock())//30)}).status_code==303
    assert h.post('/account/mfa/recovery-download',data=data).status_code==400


def test_settings_login_redirect_keeps_only_allowlisted_return():
    from urllib.parse import urlsplit,parse_qs
    h,mfa,address,_=setup()
    token=csrf(h)
    h.post('/logout',data={'csrf':token})
    result=h.get('/account/mfa')
    assert result.status_code==302 and result.location.startswith('/login?flow=')
    flow=parse_qs(urlsplit(result.location).query)['flow'][0]
    token=h.csrf(result.location)
    h.clock.advance(61)
    result=h.post('/login',data={'csrf':token,'flow':flow,'email':'mfa@example.test'})
    flow=parse_qs(urlsplit(result.location).query)['flow'][0]
    result=h.post('/login/verify',data={'csrf':token,'flow':flow,'code':h.mailbox.last_code('mfa@example.test')})
    assert result.location=='/account/mfa'


def test_enrollment_qr_uses_self_hosted_scripts_and_same_manual_secret():
    h, _, _, _ = setup()
    token, secret, _ = begin(h)
    response = h.post('/account/mfa/confirm', data={'csrf': token, 'saved': 'yes', 'code': 'invalid'})
    html = response.get_data(as_text=True)
    assert f'data-secret="{secret}"' in html
    assert f'<code class="auth-address">{secret}</code>' in html
    assert '<details class="auth-mfa-manual">' in html
    assert 'src="/static/qrcode.js"' in html
    assert 'src="/static/mfa-qr.js"' in html
    assert 'otpauth://' not in html
    assert "script-src 'self'" in response.headers['Content-Security-Policy']
    assert 'no-store' in response.headers['Cache-Control']


def test_success_management_and_disable_are_separate_pages():
    h, _, _, _ = setup()
    assert h.get('/account/mfa/success').location == '/account/mfa'
    assert h.get('/account/mfa/disable').location == '/account/mfa'
    token, secret, _ = begin(h)
    result = h.post('/account/mfa/confirm', data={'csrf': token, 'saved': 'yes', 'code': totp(base64.b32decode(secret), int(h.clock())//30)})
    assert result.location == '/account/mfa/success'
    success = h.get(result.location).get_data(as_text=True)
    assert 'role="status"' in success
    assert '/account/mfa/disable' not in success
    assert 'name="email_code"' not in success
    settings = h.get('/account/mfa').get_data(as_text=True)
    assert 'href="/account/mfa/disable"' in settings
    assert 'name="email_code"' not in settings
    closing = h.get('/account/mfa/disable').get_data(as_text=True)
    assert 'action="/account/mfa/disable"' in closing
    assert 'name="email_code"' in closing and 'name="code"' in closing
    h.clock.advance(61)
    sent = h.post('/account/mfa/code', data={'csrf': csrf(h)}).get_data(as_text=True)
    assert 'action="/account/mfa/disable"' in sent


def test_mfa_management_uses_authenticated_settings_layout():
    h, _, _, _ = setup()
    html = h.get('/account/mfa').get_data(as_text=True)
    assert 'account-security' in html
    assert 'alternate-link__message' not in html
    assert 'binary-motion-toggle' not in html
    assert 'login-body-message' not in html


def test_expired_second_factor_page_removes_input_and_does_not_consume_recovery():
    h, mfa, address, _ = setup()
    _, codes = enroll(h)
    token = primary(h)
    assert 'name="code"' in h.get('/login/mfa').get_data(as_text=True)
    h.clock.advance(301)
    assert 'name="code"' not in h.get('/login/mfa').get_data(as_text=True)
    result = h.post('/login/mfa', data={'csrf':token, 'code':codes[0]})
    assert result.status_code == 400
    assert 'name="code"' not in result.get_data(as_text=True)
    assert h.get('/').location == '/login'
    token = primary(h)
    assert h.post('/login/mfa', data={'csrf':token, 'code':codes[0]}).status_code == 302
