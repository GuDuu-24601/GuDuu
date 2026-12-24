# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import re
from types import SimpleNamespace
from urllib.parse import parse_qs,urlsplit
import pytest
from sqlalchemy import select
from guduu_editions import Capability, EditionAssembly
from guduu_node_identity.web import create_app
from guduu_node_identity.social_login import SocialLogin,install_schema,configs,links,transactions
from guduu_node_identity.service import IdentityError
from helpers import Harness,ISSUER

class Adapter:
    names={'google':'Google','apple':'Apple'}
    def validate(self,p,c):
        if p not in self.names or len(c['secret'])<16: raise ValueError()
    def authorization(self,p,c,callback,state,nonce,verifier):
        return 'https://provider.example/auth?state='+state
    def exchange(self,p,c,code,callback,nonce,verifier,now):
        if code!='valid': raise ValueError('private-provider-token')
        return {'issuer':'https://provider.example','subject':'external-one','email':'social@example.com'}

@pytest.fixture
def env():
    h=Harness();h.login('operator@example.com')
    with h.client.session_transaction(base_url=ISSUER) as s: actor=s['address']
    install_schema(h.engine)
    social=SocialLogin(h.engine,h.settings,Adapter())
    trust=SimpleNamespace(can_operate=lambda address, store: address == actor and not store.is_external(address), operators={actor},providers=(),clients=(),account_allowed=lambda a:True,mount=lambda *a:None,provider=lambda p:None)
    from guduu_node_identity.federation_store import install_schema as install_federation
    install_federation(h.engine)
    app=create_app(h.settings,h.engine,EditionAssembly('global',{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox}),clock=h.clock,trust_management=trust,social_login=social)
    h.app=app;h.client=app.test_client();h.login('operator@example.com')
    return h,social,actor

def csrf(response): return re.search(r'name="csrf" value="([^"]+)"',response.get_data(as_text=True)).group(1)
def config(env,p='google'):
    h,social,actor=env
    social.save(p,0,dict(client_id='test.client',secret='test-secret-only-000000',team_id='',key_id=''),actor,int(h.clock()),social_store(h))
    return social.config(p)
def social_store(h):
    from guduu_node_identity.store import IdentityStore
    return IdentityStore(h.engine)
def enable(env,p='google'):
    c=config(env,p)
    with env[0].engine.begin() as conn: conn.execute(configs.update().where(configs.c.provider==p).values(tested=True))
    env[1].enable(p,c['version'],True)
def start(h,p='google',mode='login'):
    token=h.csrf()
    response=h.post('/social/start/'+p,data={'csrf':token,'mode':mode})
    assert response.status_code==303,response.get_data(as_text=True)
    return parse_qs(urlsplit(response.location).query)['state'][0]
def callback(h,state,p='google',code='valid',method='GET'):
    if method=='POST': return h.post('/social/callback/'+p,data={'state':state,'code':code})
    return h.get('/social/callback/'+p+'?state='+state+'&code='+code)
def finish(h,state):
    response=callback(h,state)
    assert response.status_code==303
    return h.get(response.location)

def test_admin_access_and_write_only_versioned_secrets(env):
    h,social,actor=env
    assert h.get('/node-admin/login').status_code==200
    assert h.post('/node-admin/login/google',data={}).status_code==400
    c=config(env)
    html=h.get('/node-admin/login').get_data(as_text=True)
    assert 'test-secret-only' not in html and 'test.client' in html
    with h.engine.connect() as conn:
        assert b'test-secret-only' not in conn.execute(select(configs.c.payload)).scalar_one()
    with pytest.raises(IdentityError): social.enable('google',c['version'],True)
    with pytest.raises(IdentityError): config(env)
    h.clock.advance(301)
    assert h.get('/node-admin/login').status_code==403
    h.client=h.app.test_client();h.login('ordinary@example.com')
    assert h.get('/node-admin/login').status_code==403

@pytest.mark.parametrize('provider',['google','apple'])
def test_browser_start_preserves_form_policy_and_callback_binding(env,provider):
    h,social,_=env;enable(env,provider)
    response=h.post('/social/start/'+provider,data={'csrf':h.csrf()},headers={'Accept':'text/html,application/xhtml+xml,application/signed-exchange;v=b3;q=0.7'})
    assert response.status_code==200
    html=response.get_data(as_text=True)
    assert 'data-federation-return' in html
    assert 'handoff.js' in html
    assert 'auth.css' not in html and 'language.js' not in html
    assert 'login-body-card' not in html
    assert len(html.encode()) < 3000
    assert 'https://provider.example' not in response.headers['Content-Security-Policy']
    state=re.search(r'https://provider.example/auth\?state=([A-Za-z0-9_-]+)',html).group(1)
    returned=callback(h,state,provider)
    assert returned.status_code==303
    assert h.get(returned.location).status_code==302
    with h.engine.connect() as conn:
        assert conn.execute(select(links.c.provider)).scalar_one()==provider

def test_real_test_callback_required_before_enable_and_test_creates_no_account(env):
    h,social,_=env;config(env)
    state=start(h,mode='test')
    assert finish(h,state).status_code==303
    assert social.config('google')['tested']
    with h.engine.connect() as conn: assert conn.execute(select(links)).first() is None
    social.enable('google',1,True)
    assert social.available()==['google']
    c=social.config('google');social.save('google',c['version'],c['data'],env[2],int(h.clock()),social_store(h))
    assert not social.config('google')['tested'] and not social.available()

def test_first_login_then_existing_subject_login_does_not_merge_by_email(env):
    h,social,_=env;enable(env)
    state=start(h);response=finish(h,state);assert response.status_code==302
    with h.client.session_transaction(base_url=ISSUER) as s: address=s['address']
    assert social_store(h).account_by_email('social@example.com').address==address
    state=start(h);assert finish(h,state).status_code==302
    with h.client.session_transaction(base_url=ISSUER) as s: assert s['address']==address
    with h.engine.connect() as conn: assert len(conn.execute(select(links)).all())==1

def test_same_email_requires_explicit_fresh_account_link(env):
    h,social,_=env;enable(env);h.login('social@example.com')
    with h.client.session_transaction(base_url=ISSUER) as s: address=s['address']
    assert finish(h,start(h)).status_code==409
    assert finish(h,start(h,mode='link')).status_code==303
    with h.engine.connect() as conn: assert conn.execute(select(links.c.address)).scalar_one()==address

def test_invitation_only_blocks_new_registration_but_not_existing_login(env):
    h,social,_=env;enable(env)
    identity={'subject':'new','email':'new@example.com'}
    with pytest.raises(IdentityError) as error: social.provision('google',social.config('google'),identity,int(h.clock()),allow_registration=False)
    assert error.value.status==403
    with h.engine.connect() as conn: assert conn.execute(select(links)).first() is None

def test_cookie_state_provider_replay_and_changed_config_rejected(env):
    h,social,_=env;enable(env)
    state=start(h)
    other=h.app.test_client()
    assert other.get('/social/callback/google?state='+state+'&code=valid',base_url=ISSUER).status_code==400
    assert callback(h,state,p='apple').status_code==400
    assert callback(h,state).status_code==303
    assert callback(h,state).status_code==400
    response=h.get('/social/complete?state='+state);assert response.status_code==302
    assert h.get('/social/complete?state='+state).status_code==400
    state=start(h);social.enable('google',social.config('google')['version'],False)
    assert callback(h,state).status_code==409

def test_apple_post_requires_lax_session_again_before_finalization(env):
    h,social,_=env;enable(env,'apple')
    state=start(h,'apple')
    # The callback is protected by its dedicated cookie even when Lax session is absent.
    identity_cookie=h.client.get_cookie('guduu_identity',domain='id.node.example')
    h.client.delete_cookie('guduu_identity',domain='id.node.example')
    result=callback(h,state,'apple',method='POST');assert result.status_code==303
    assert h.client.get_cookie('guduu_identity',domain='id.node.example') is None
    h.client.set_cookie('guduu_identity',identity_cookie.value,domain='id.node.example')
    assert h.get(result.location).status_code==302

def test_callback_errors_do_not_leak_provider_details(env):
    h,social,_=env;enable(env)
    result=callback(h,start(h),code='invalid')
    assert result.status_code==400 and 'private-provider-token' not in result.get_data(as_text=True)

def test_session_change_cannot_complete_another_tabs_link(env):
    h,social,_=env;enable(env)
    state=start(h,mode='link');assert callback(h,state).status_code==303
    h.login('different@example.com')
    assert h.get('/social/complete?state='+state).status_code==400
    with h.engine.connect() as conn: assert conn.execute(select(links)).first() is None

def test_login_card_has_parallel_buttons_and_no_server_selection(env):
    h,social,_=env
    html=h.get('/login').get_data(as_text=True)
    assert 'social-buttons' in html and 'social-logo-google' in html and 'social-logo-apple' in html
    assert 'node-picker' not in html and 'node-address' not in html
    assert html.count('class="social-button" disabled')==2

def test_social_primary_still_requires_existing_totp(env):
    from guduu_node_identity.mfa import Mfa, install_schema as install_mfa
    h,social,actor=env;enable(env)
    assert finish(h,start(h,mode='link')).status_code==303
    install_mfa(h.engine)
    mfa=Mfa(h.engine,h.settings)
    from guduu_node_identity.mfa import factors, totp
    import base64
    secret=b'12345678901234567890'
    with h.engine.begin() as conn:
        conn.execute(factors.insert().values(address=actor,generation=1,enabled=True,secret=mfa.seal(actor,{'secret':base64.b32encode(secret).decode()}),counter=-1,attempt_window=0,attempts=0))
    trust=SimpleNamespace(can_operate=lambda address, store: address == actor and not store.is_external(address), operators={actor},providers=(),clients=(),account_allowed=lambda a:True,mount=lambda *a:None,provider=lambda p:None)
    h.app=create_app(h.settings,h.engine,EditionAssembly('global',{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox}),clock=h.clock,trust_management=trust,social_login=social,mfa_enrollment=True)
    h.client=h.app.test_client()
    response=finish(h,start(h))
    assert response.status_code==303 and response.location=='/login/mfa'
    assert h.get('/').location=='/login'
    with h.client.session_transaction(base_url=ISSUER) as session: challenge=session['mfa_pending']
    response=h.post('/login/mfa',data={'csrf':h.csrf('/login/mfa'),'challenge':challenge,'code':totp(secret,int(h.clock())//30)})
    assert response.status_code==302
    assert h.get('/').status_code==200

def test_invite_policy_http_rejects_new_social_account_but_allows_existing_link(env):
    from guduu_node_identity.server_access import ServerAccess, install_schema as install_access
    h,social,actor=env;enable(env)
    assert finish(h,start(h,mode='link')).status_code==303
    install_access(h.engine)
    h.app=create_app(h.settings,h.engine,EditionAssembly('global',{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox}),clock=h.clock,social_login=social,server_access=ServerAccess(h.engine,'invite'))
    h.client=h.app.test_client()
    assert finish(h,start(h)).status_code==302
    original=social.adapter.exchange
    social.adapter.exchange=lambda *a:dict(subject='new-external',email='new-social@example.com')
    assert finish(h,start(h)).status_code==403
    assert social_store(h).account_by_email('new-social@example.com') is None
    social.adapter.exchange=original


@pytest.mark.parametrize('provider', ['google', 'apple'])
def test_inline_start_returns_destination_and_preserves_callback_binding(env, provider):
    h, social, _ = env
    enable(env, provider)
    response = h.post('/social/start/' + provider, data={'csrf': h.csrf()}, headers={'Accept': 'application/json'})
    assert response.status_code == 200
    assert response.mimetype == 'application/json'
    assert set(response.json) == {'continuation'}
    assert 'Location' not in response.headers
    assert response.headers['Cache-Control'] == 'no-store'
    assert "connect-src 'self';" in response.headers['Content-Security-Policy']
    state = re.search(r'https://provider.example/auth\?state=([A-Za-z0-9_-]+)', response.json['continuation']).group(1)
    returned = callback(h, state, provider)
    assert returned.status_code == 303
    assert h.get(returned.location).status_code == 302
    with h.engine.connect() as conn:
        assert conn.execute(select(links.c.provider)).scalar_one() == provider


def test_inline_start_still_requires_csrf(env):
    h, _, _ = env
    enable(env)
    assert h.post('/social/start/google', data={}, headers={'Accept': 'application/json'}).status_code == 400

# Native apps keep Identity cookies; the system browser only transports the result.
def native_start(h,p='google'):
    response=h.post('/social/start/'+p,data={'csrf':h.csrf(),'native_desktop':'1'})
    assert response.status_code==303
    return parse_qs(urlsplit(response.location).query)['state'][0]

@pytest.mark.parametrize('provider,method',[('google','GET'),('apple','POST')])
def test_native_social_relay_requires_original_app_binding_to_finish(env,provider,method):
    h,social,_=env;enable(env,provider)
    state=native_start(h,provider)
    browser=h.app.test_client()
    path='/social/callback/'+provider
    values={'state':state,'code':'valid'}
    result=browser.post(path,data=values,base_url=ISSUER) if method=='POST' else browser.get(path,query_string=values,base_url=ISSUER)
    assert result.status_code==303
    assert urlsplit(result.location).scheme=='co.guduu.desktop.auth'
    assert urlsplit(result.location).netloc=='social-callback'
    assert result.headers['Cache-Control']=='no-store'
    assert browser.get_cookie('guduu_identity',domain='id.node.example') is None
    with h.engine.connect() as conn:
        assert conn.execute(select(transactions.c.stage)).scalar_one()=='pending'
        assert conn.execute(select(links)).first() is None
    returned={**values,'native_return':'1'}
    assert browser.get(path,query_string=returned,base_url=ISSUER).status_code==400
    # Attempt without the cookie did not consume the app's transaction.
    accepted=h.get(path,query_string=returned)
    assert accepted.status_code==303
    assert h.get(accepted.location).status_code==302
    assert h.get(path,query_string=returned).status_code==400
    with h.engine.connect() as conn: assert conn.execute(select(links.c.provider)).scalar_one()==provider

def test_native_relay_rejects_expiry_policy_changes_and_non_login_modes(env):
    h,social,_=env;enable(env)
    for mode in ['link','test']:
        assert h.post('/social/start/google',data={'csrf':h.csrf(),'native_desktop':'1','mode':mode}).status_code==400
    state=native_start(h);h.clock.advance(601)
    assert callback(h,state).status_code==400
    state=native_start(h)
    social.enable('google',social.config('google')['version'],False)
    assert callback(h,state).status_code==409

def test_native_errors_and_malformed_callbacks_never_authenticate(env):
    h,social,_=env;enable(env)
    state=native_start(h)
    browser=h.app.test_client()
    path='/social/callback/google'
    assert browser.get(path,query_string={'state':state,'code':'valid','error':'denied'},base_url=ISSUER).status_code==400
    result=browser.get(path,query_string={'state':state,'error':'private-provider-details'},base_url=ISSUER)
    assert result.status_code==303 and 'private-provider-details' not in result.location
    assert h.get(path,query_string={'state':state,'error':'access_denied','native_return':'1'}).status_code==400
    assert callback(h,state,p='apple').status_code==400
    with h.engine.connect() as conn: assert conn.execute(select(links)).first() is None
