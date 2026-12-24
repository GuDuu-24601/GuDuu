# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The account history projection never exposes another owner or diagnostics."""
from unittest.mock import patch
import time

import pytest
from sqlalchemy import insert, update
from helpers import Harness
from guduu_node_identity.schema import event, account
from guduu_node_identity import security_history


def logged_in():
    h = Harness()
    h.login('owner@example.com')
    rows = h.get('/account/security.json').json['rows']
    with h.engine.connect() as conn:
        address = conn.execute(account.select()).mappings().first()['address']
    assert {row['kind'] for row in rows} == {'register'}
    return h, address


def test_owner_projection_pagination_and_private_fields():
    h, address = logged_in()
    with h.engine.begin() as conn:
        for n in range(56):
            conn.execute(insert(event).values(kind='login', subject=address, ip_hash='secret-ip',
                         detail='private detail', ok=True, created_at=int(h.clock())))
        conn.execute(insert(event).values(kind='login', subject='someone-else', ok=True, created_at=1))
        conn.execute(insert(event).values(kind='code_verify', subject='', ok=False, created_at=1))
    first = h.get('/account/security.json')
    assert first.headers['Cache-Control'] == 'no-store'
    assert len(first.json['rows']) == 50
    second = h.get('/account/security.json?before=' + first.json['next']).json
    assert len(second['rows']) == 7 and second['next'] is None
    rows = first.json['rows'] + second['rows']
    assert len({r['id'] for r in rows}) == 57
    assert all(set(r) == {'id', 'kind', 'ok', 'created_at'} for r in rows)
    assert 'secret' not in first.get_data(as_text=True)


@pytest.mark.parametrize('query', ['subject=other','address=other','before=0','before=-1',
    'before=abc','before=9999999999999999999','before=1&before=2','limit=999'])
def test_cannot_select_other_owners_or_unbounded_pages(query):
    h, _ = logged_in()
    assert h.get('/account/security.json?' + query).status_code == 400


def test_anonymous_and_disabled_accounts_cannot_read():
    h = Harness()
    assert h.get('/account/security.json').status_code == 401
    assert h.get('/account/security').headers['Location'] == '/login'
    h, address = logged_in()
    with h.engine.begin() as conn:
        conn.execute(update(account).where(account.c.address == address).values(status='disabled'))
    assert h.get('/account/security.json').status_code == 401


def test_revocation_while_reading_discards_result():
    h, address = logged_in()
    original = security_history.history
    def revoke(*args):
        result = original(*args)
        with h.engine.begin() as conn:
            conn.execute(update(account).where(account.c.address == address).values(status='disabled'))
        return result
    with patch.object(security_history, 'history', side_effect=revoke):
        response = h.get('/account/security.json')
    assert response.status_code == 401 and 'rows' not in response.json


def test_query_failure_does_not_expose_diagnostics():
    h, _ = logged_in()
    with patch.object(security_history, 'history', side_effect=RuntimeError('secret')):
        response = h.get('/account/security.json')
    assert response.status_code == 503 and 'secret' not in response.get_data(as_text=True)


def test_logout_record_and_session_clear():
    h, address = logged_in()
    assert h.post('/logout', data={'csrf': h.csrf('/')}).status_code == 302
    assert h.get('/account/security.json').status_code == 401
    with h.engine.connect() as conn:
        row = conn.execute(event.select().where(event.c.kind == 'logout')).mappings().one()
    assert row['subject'] == address and row['ok']


def test_logout_clears_session_even_if_recording_fails():
    from guduu_node_identity.store import IdentityStore
    h, _ = logged_in()
    csrf = h.csrf('/')
    with patch.object(IdentityStore, 'record_event', side_effect=RuntimeError('private diagnostic')):
        assert h.post('/logout', data={'csrf': csrf}).status_code == 302
    assert h.get('/account/security.json').status_code == 401


@pytest.mark.parametrize('locale,title', [('en','Account security history'),('zh-TW','帳號安全記錄'),
    ('ja','アカウントのセキュリティ履歴'),('ko','계정 보안 기록')])
def test_localized_page_and_account_entry(locale,title):
    h, _ = logged_in()
    headers = {'Accept-Language': locale}
    assert '/account/security' in h.get('/',headers=headers).get_data(as_text=True)
    response = h.get('/account/security',headers=headers)
    assert response.status_code == 200 and title in response.get_data(as_text=True)
    assert 'owner@example.com' not in response.get_data(as_text=True)


def test_html_failure_remains_localized_and_does_not_show_empty_success():
    h, _ = logged_in()
    with patch.object(security_history, 'history', side_effect=RuntimeError('secret')):
        response = h.get('/account/security', headers={'Accept-Language':'en'})
    html = response.get_data(as_text=True)
    assert response.status_code == 503
    assert 'Unable to continue right now' in html and 'Back to account' in html
    assert 'No security records yet' not in html and 'secret' not in html


def test_two_sessions_share_database_but_never_security_history():
    h, _ = logged_in()
    owner_client = h.client
    owner_rows = h.get('/account/security.json').json['rows']
    h.client = h.app.test_client()
    h.login('second@example.com')
    second_rows = h.get('/account/security.json').json['rows']
    assert owner_rows and second_rows
    assert {row['id'] for row in owner_rows}.isdisjoint(
        row['id'] for row in second_rows)
    assert h.get('/account/security.json?subject=owner@example.com').status_code == 400
    h.client = owner_client
    assert h.get('/account/security.json').json['rows'] == owner_rows


def test_expired_signed_session_cannot_read_history():
    signed_at = int(time.time())
    with patch('itsdangerous.timed.time.time', return_value=signed_at):
        h, _ = logged_in()
    lifetime = int(h.app.permanent_session_lifetime.total_seconds())
    with patch('itsdangerous.timed.time.time', return_value=signed_at + lifetime + 1):
        response = h.get('/account/security.json')
        assert response.status_code == 401 and 'rows' not in response.json
        assert h.get('/account/security').headers['Location'] == '/login'


def test_history_rejects_writes_without_changing_records():
    h, _ = logged_in()
    original = h.get('/account/security.json').json
    assert h.post('/account/security.json', json={'subject': 'other'}).status_code == 405
    assert h.get('/account/security.json').json == original


@pytest.mark.parametrize('locale', ['en', 'zh-TW', 'ja', 'ko'])
def test_language_switch_returns_to_security_history(locale):
    h, _ = logged_in()
    original = h.get('/account/security.json').json
    page = h.get('/account/security').get_data(as_text=True)
    assert 'name="return_path" value="/account/security"' in page
    response = h.post('/language', data={
        'csrf': h.csrf('/account/security'),
        'language': locale, 'return_path': '/account/security',
    })
    assert response.status_code == 302
    assert response.headers['Location'] == '/account/security'
    assert h.get('/account/security').headers['Content-Language'] == locale
    assert h.get('/account/security.json').json == original
