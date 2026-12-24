# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from unittest.mock import patch
import pytest
from helpers import Harness, make_settings
from guduu_node_identity import SettingsError


def test_resend_requires_csrf_uses_pending_email_and_invalidates_previous_code():
    h = Harness()
    token = h.csrf('/signup')
    assert h.post('/login/resend', data={'csrf':token}).status_code == 302
    with patch('guduu_node_identity.service.generate_code', side_effect=['123456', '654321']):
        h.post('/login', data={'csrf':token, 'email':'test@example.com', 'auth_mode':'signup'})
        assert h.post('/login/resend', data={}).status_code == 400
        assert h.post('/login/resend', data={'csrf':token}).status_code == 429
        assert len(h.mailbox.sent) == 1
        h.clock.advance(61)
        response = h.post('/login/resend', data={'csrf':token, 'email':'other@example.com'})
        assert response.status_code == 302
        assert h.mailbox.sent[-1][0] == 'test@example.com'
        assert 'Code resent.' in h.get('/login/verify').get_data(as_text=True)
        h.get('/login/verify')
        assert len(h.mailbox.sent) == 2  # refresh does not send mail
        assert h.post('/login/verify', data={'csrf':token,'code':'123456'}).status_code == 400
        assert h.post('/login/verify', data={'csrf':token,'code':'654321'}).status_code == 302


def test_expired_code_can_be_resent_and_stale_oauth_starts_fresh():
    h = Harness(web_client_url='https://app.node.example')
    _, challenge = h.pkce()
    authorize = h.authorize_url(challenge)
    h.get(authorize)
    token = h.csrf('/signup')
    h.post('/login', data={'csrf':token,'email':'test@example.com','auth_mode':'signup'})
    h.clock.advance(601)
    assert h.post('/login/verify', data={'csrf':token,'code':h.mailbox.last_code('test@example.com')}).status_code == 400
    assert h.post('/login/resend', data={'csrf':token}).status_code == 302
    response = h.post('/login/verify', data={'csrf':token,'code':h.mailbox.last_code('test@example.com')})
    with h.client.session_transaction(base_url='https://id.node.example') as session:
        expected_account = session['address']
    assert response.headers['Location'] == 'https://app.node.example/login?continue=1#account=' + expected_account


def test_direct_signup_returns_only_to_operator_configured_client():
    h = Harness(web_client_url='https://app.node.example/')
    token = h.csrf('/signup?next=https://evil.example')
    h.post('/login', data={'csrf':token,'email':'new@example.com','auth_mode':'signup','next':'https://evil.example'})
    response = h.post('/login/verify', data={'csrf':token,'code':h.mailbox.last_code('new@example.com')})
    with h.client.session_transaction(base_url='https://id.node.example') as session:
        expected_account = session['address']
    assert response.headers['Location'] == 'https://app.node.example/login?continue=1#account=' + expected_account
    assert 'https://app.node.example' in response.headers['Content-Security-Policy']
    assert 'evil.example' not in response.headers['Content-Security-Policy']


def test_resend_delivery_failure_does_not_report_success():
    h = Harness()
    token = h.csrf()
    h.post('/login', data={'csrf':token,'email':'test@example.com'})
    h.clock.advance(61)
    h.mailbox.fail = True
    result = h.post('/login/resend', data={'csrf':token})
    assert result.status_code == 502
    assert 'Could not send the code.' in result.get_data(as_text=True)
    assert 'Code resent.' not in result.get_data(as_text=True)


@pytest.mark.parametrize('value',['http://app.example','https://u:p@app.example','https://app.example/path','https://app.example/?next=evil','javascript:evil'])
def test_reject_invalid_web_client_config(value):
    with pytest.raises(SettingsError):
        make_settings(web_client_url=value)


@pytest.mark.parametrize('age', [61, 600, None, -1])
def test_resume_only_preserved_for_recent_timestamp(age):
    h = Harness(web_client_url='https://app.node.example')
    _, challenge = h.pkce()
    authorize = h.authorize_url(challenge)
    h.get(authorize)
    if age is None:
        with h.client.session_transaction(base_url='https://id.node.example') as session:
            session.pop('resume_created_at')
    else:
        h.clock.advance(age)
    token = h.csrf('/signup')
    h.post('/login', data={'csrf':token,'email':'test@example.com'})
    response = h.post('/login/verify', data={'csrf':token,'code':h.mailbox.last_code('test@example.com')})
    with h.client.session_transaction(base_url='https://id.node.example') as session:
        expected_account = session['address']
    expected = authorize if age == 61 else 'https://app.node.example/login?continue=1#account=' + expected_account
    assert response.headers['Location'] == expected
