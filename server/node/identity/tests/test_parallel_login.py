# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Separate browser tabs share cookies, but must not share a login continuation."""
import re
from urllib.parse import urlsplit, parse_qs
from helpers import Harness


def fields(response):
    return dict(re.findall(r'name="(csrf|flow)" value="([^"]+)"', response.get_data(as_text=True)))


def begin(h, state):
    _, challenge = h.pkce()
    authorize = h.authorize_url(challenge, state=state)
    response = h.get(authorize)
    return authorize, fields(h.get(response.headers['Location']))


def test_later_login_page_does_not_replace_first_tabs_callback():
    h = Harness()
    first, a = begin(h, 'first-tab')
    second, b = begin(h, 'second-tab')
    response = h.post('/login', data={**a, 'email':'first@example.com'})
    verify = fields(h.get(response.headers['Location']))
    response = h.post('/login/verify', data={**verify, 'code':h.mailbox.last_code('first@example.com')})
    assert response.headers['Location'] == first
    assert response.headers['Location'] != second


def test_two_verification_pages_do_not_replace_email_or_callback():
    h = Harness()
    first, a = begin(h, 'first-tab')
    first_verify = h.post('/login', data={**a, 'email':'first@example.com'}).headers['Location']
    first_fields = fields(h.get(first_verify))
    _, b = begin(h, 'second-tab')
    h.post('/login', data={**b, 'email':'second@example.com'})
    response = h.post('/login/verify', data={**first_fields, 'code':h.mailbox.last_code('first@example.com')})
    assert response.status_code == 302
    assert response.headers['Location'] == first
    result = h.get(response.headers['Location'])
    assert parse_qs(urlsplit(result.headers['Location']).query)['state'] == ['first-tab']

def test_flow_is_tamper_resistant_and_bound_to_the_browser_session():
    h = Harness()
    _, a = begin(h, 'first-tab')
    token = a['flow']
    corrupted = token[:40] + ('A' if token[40] != 'A' else 'B') + token[41:]
    assert h.post('/login', data={**a, 'flow':corrupted, 'email':'first@example.com'}).status_code == 400
    other = h.app.test_client()
    other_fields = fields(other.get('/login', base_url='https://id.node.example'))
    assert other.post('/login', base_url='https://id.node.example', data={**other_fields, 'flow':token, 'email':'first@example.com'}).status_code == 400
    assert not h.mailbox.sent


def test_resend_stays_with_its_tabs_email_and_return_target():
    h = Harness()
    first, a = begin(h, 'first-tab')
    location = h.post('/login', data={**a, 'email':'first@example.com'}).headers['Location']
    assert 'first@example.com' not in location and 'first%40example.com' not in location
    a_verify = fields(h.get(location))
    _, b = begin(h, 'second-tab')
    h.post('/login', data={**b, 'email':'second@example.com'})
    h.clock.advance(61)
    result = h.post('/login/resend', data=a_verify)
    assert h.mailbox.sent[-1][0] == 'first@example.com'
    repeated = fields(h.get(result.headers['Location']))
    result = h.post('/login/verify', data={**repeated, 'code':h.mailbox.last_code('first@example.com')})
    assert result.headers['Location'] == first


def test_verification_error_and_language_change_keep_the_same_flow():
    h = Harness()
    first, a = begin(h, 'first-tab')
    location = h.post('/login', data={**a, 'email':'first@example.com'}).headers['Location']
    a_verify = fields(h.get(location))
    wrong = f"{(int(h.mailbox.last_code('first@example.com'))+1)%1000000:06d}"
    error = h.post('/login/verify', data={**a_verify, 'code':wrong})
    assert error.status_code == 400 and fields(error)['flow'] == a_verify['flow']
    language = h.post('/language', data={**a_verify, 'language':'ja', 'return_path':'/login/verify'})
    assert parse_qs(urlsplit(language.headers['Location']).query)['flow'] == [a_verify['flow']]
    result = h.post('/login/verify', data={**fields(h.get(language.headers['Location'])), 'code':h.mailbox.last_code('first@example.com')})
    assert result.headers['Location'] == first


def test_successful_login_invalidates_other_old_forms_without_switching_identity():
    h = Harness()
    _, a = begin(h, 'first-tab')
    a_verify = fields(h.get(h.post('/login', data={**a, 'email':'first@example.com'}).headers['Location']))
    _, b = begin(h, 'second-tab')
    b_verify = fields(h.get(h.post('/login', data={**b, 'email':'second@example.com'}).headers['Location']))
    assert h.post('/login/verify', data={**a_verify, 'code':h.mailbox.last_code('first@example.com')}).status_code == 302
    # Even substituting the current CSRF cannot make an old continuation valid.
    csrf = h.csrf()
    assert h.post('/login/verify', data={**b_verify, 'csrf':csrf, 'code':h.mailbox.last_code('second@example.com')}).status_code == 400


def test_expired_flow_is_rejected_before_sending_mail():
    h = Harness()
    _, a = begin(h, 'first-tab')
    h.clock.advance(1801)
    assert h.post('/login', data={**a, 'email':'first@example.com'}).status_code == 400
    assert not h.mailbox.sent


def test_stale_oauth_flow_returns_to_trusted_client_after_verification():
    h = Harness(web_client_url='https://app.node.example')
    _, a = begin(h, 'first-tab')
    h.clock.advance(601)
    a_verify = fields(h.get(h.post('/login', data={**a, 'email':'first@example.com'}).headers['Location']))
    result = h.post('/login/verify', data={**a_verify, 'code':h.mailbox.last_code('first@example.com')})
    with h.client.session_transaction(base_url='https://id.node.example') as session:
        expected_account = session['address']
    assert result.headers['Location'] == 'https://app.node.example/login?continue=1#account=' + expected_account


def test_forced_login_finishes_once_with_its_original_continuation():
    h = Harness()
    _, challenge = h.pkce()
    authorize = h.authorize_url(challenge, prompt='login')
    a = fields(h.get(h.get(authorize).headers['Location']))
    a_verify = fields(h.get(h.post('/login', data={**a, 'email':'first@example.com'}).headers['Location']))
    result = h.post('/login/verify', data={**a_verify, 'code':h.mailbox.last_code('first@example.com')})
    completed = h.get(result.headers['Location'])
    assert parse_qs(urlsplit(completed.headers['Location']).query).get('code')


def test_direct_second_account_return_carries_new_identity_not_old_cookie():
    h = Harness(web_client_url='https://app.node.example')
    h.login('first@example.com')
    with h.client.session_transaction(base_url='https://id.node.example') as session:
        first = session['address']
    a = fields(h.get('/login'))
    verify = fields(h.get(h.post('/login', data={**a, 'email':'second@example.com'}).headers['Location']))
    result = h.post('/login/verify', data={**verify, 'code':h.mailbox.last_code('second@example.com')})
    with h.client.session_transaction(base_url='https://id.node.example') as session:
        second = session['address']
    assert first != second
    assert parse_qs(urlsplit(result.headers['Location']).fragment) == {'account': [second]}
    assert 'second@example.com' not in result.headers['Location']


def test_web_otp_handoff_binds_second_account_before_mas_shared_cookie_selection():
    h = Harness(web_client_url='https://app.node.example')
    h.login('first@example.com')
    _, challenge = h.pkce()
    authorize = h.authorize_url(challenge, prompt='login', guduu_web_login='1')
    a = fields(h.get(h.get(authorize).headers['Location']))
    verify = fields(h.get(h.post('/login', data={**a, 'email':'second@example.com'}).headers['Location']))
    response = h.post('/login/verify', data={**verify, 'code':h.mailbox.last_code('second@example.com')})
    target = urlsplit(response.headers['Location'])
    assert target.netloc == 'app.node.example' and target.path == '/login'
    account = parse_qs(target.fragment)['account'][0]
    # Re-selecting this exact verified cookie requires no second email code.
    result = h.get(h.authorize_url(challenge, login_hint=account, guduu_web_login='1'))
    assert parse_qs(urlsplit(result.headers['Location']).query).get('code')
    assert len(h.mailbox.sent) == 2


def test_a_different_identity_cookie_cannot_satisfy_the_requested_account():
    h = Harness()
    h.login('first@example.com')
    _, challenge = h.pkce()
    response = h.get(h.authorize_url(challenge, login_hint='guduu1'+'a'*38))
    assert urlsplit(response.headers['Location']).path == '/login'
    assert not parse_qs(urlsplit(response.headers['Location']).query).get('code')


def test_authenticated_identity_home_keeps_its_account_when_entering_the_client():
    h = Harness(web_client_url='https://app.node.example')
    h.login('second@example.com')
    with h.client.session_transaction(base_url='https://id.node.example') as session:
        address = session['address']
    html = h.get('/').get_data(as_text=True)
    assert 'href="https://app.node.example/login?continue=1#account=' + address + '"' in html


def test_explicit_other_account_never_reuses_an_old_tabs_callback():
    h = Harness(web_client_url='https://app.node.example')
    first, _ = begin(h, 'abandoned-tab')
    fresh = fields(h.get('/login?fresh=1'))
    verify = fields(h.get(h.post('/login', data={**fresh, 'email':'second@example.com'}).headers['Location']))
    response = h.post('/login/verify', data={**verify, 'code':h.mailbox.last_code('second@example.com')})
    assert response.headers['Location'].startswith('https://app.node.example/login?continue=1#account=')
    assert response.headers['Location'] != first


def test_node_identity_handoff_keeps_the_operator_node_not_a_submitted_redirect():
    h = Harness(web_client_url='https://app.node.example', web_node_origin='https://node2.example')
    form = fields(h.get('/login?node=https://attacker.example'))
    verify = fields(h.get(h.post('/login', data={**form, 'email':'node2@example.com'}).headers['Location']))
    result = h.post('/login/verify', data={**verify, 'code':h.mailbox.last_code('node2@example.com'), 'node':'https://attacker.example'})
    target = urlsplit(result.headers['Location'])
    assert target.netloc == 'app.node.example'
    assert parse_qs(target.query) == {'continue':['1'], 'node':['https://node2.example']}
    assert set(parse_qs(target.fragment)) == {'account'}
    html = h.get('/').get_data(as_text=True)
    assert 'node=https%3A%2F%2Fnode2.example' in html
    assert 'attacker.example' not in html
