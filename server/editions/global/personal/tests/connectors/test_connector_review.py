# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic provider, no real mailbox, credentials or external transport."""
import hashlib
import json
from urllib.parse import urlencode
from unittest.mock import Mock

import pytest
from test_google_connection import App, CFG
from guduu_personal.billing import task_budget
from guduu_personal.connectors import google_connection as google
from guduu_personal.privacy import connector_review as review
from guduu_personal.privacy import privacy_boundary, privacy_pairing, privacy_tasks


@pytest.fixture
def session(monkeypatch):
    app = App()
    app.ROOT = '/test'
    app.rows['a'] = dict(enabled=True, google_connection=dict(
        client=CFG['client_id'], generation='original', access_token='expired-fixture',
        refresh_token='fixture-refresh', expires=0, scopes=[google.GMAIL_SCOPE]))
    monkeypatch.setattr(google, 'config', lambda:CFG)
    monkeypatch.setattr(privacy_boundary, 'required', lambda: True)
    monkeypatch.setattr(privacy_pairing, 'required', lambda: True)
    monkeypatch.setattr(task_budget, 'ensure_dispatch', Mock())
    token = task_budget.begin(app, 'a', 'turn')
    scope = privacy_boundary._scope.set(hashlib.sha256(b'/test\x00a').hexdigest())
    def gateway(op, envelope):
        assert op == 'connector-read'
        assert 'fixture' not in json.dumps(envelope)
        raw = json.dumps(envelope['payload'], sort_keys=True, separators=(',', ':')).encode()
        return dict(envelope, id='one-use', digest=hashlib.sha256(raw).hexdigest(),
                    authority='foreground_inbox', cloud_sent=False)
    monkeypatch.setattr(privacy_tasks, 'preflight_body', Mock(side_effect=AssertionError('Unexpected card')))
    monkeypatch.setattr(privacy_boundary, 'gateway', gateway)
    try:
        yield app, review.preflight(app,'a','turn',app.rows['a'],dict(limit=2,query='in:inbox'))
    finally:
        privacy_boundary._scope.reset(scope)
        task_budget.end(token)


def test_refresh_index_and_bounded_metadata(session, monkeypatch):
    app, approval = session
    seen = []
    def send(client, request):
        seen.append(str(request.url))
        if str(request.url) == review.REFRESH:
            assert request.method == 'POST'
            return google.httpx.Response(200, json=dict(access_token='new-fixture-token',expires_in=3600),request=request)
        assert request.headers['authorization'] == 'Bearer new-fixture-token'
        assert request.method == 'GET'
        data = {'messages':[{'id':'aa'},{'id':'bb'},{'id':'cc'}]} if request.url.path.endswith('messages') else {'snippet':'example'}
        return google.httpx.Response(200,json=data,request=request)
    monkeypatch.setattr(google.httpx.Client.__bases__[0], '_send_single_request',send)
    with review.using(approval):
        result = google.gmail_read(app,'a',limit=2,query='in:inbox')
    assert [v['id'] for v in result['items']] == ['aa','bb']
    assert len(seen) == 4 and seen[0] == review.REFRESH
    assert not approval.remaining and not approval.approvals
    assert review.current() is None


def test_wrong_actor_replay_and_unlisted_details(session):
    app, approval = session
    with pytest.raises(RuntimeError):
        review.preflight(app,'b','turn',app.rows['a'],approval.scope)
    headers = dict(authorization='Bearer expired-fixture',cookie='discard')
    url = review.INBOX + '?q=in%3Ainbox&maxResults=2'
    def send(target):
        return approval.dispatch(google.httpx.Request('GET',target,headers=headers))
    with pytest.raises(RuntimeError):
        send(url+'0')
    assert 'cookie' not in send(url).headers
    with pytest.raises(RuntimeError):
        send(url)
    approval.expand({'messages':[{'id':'ab'}]})
    suffix = '?' + urlencode(review.METADATA,doseq=True)
    with pytest.raises(RuntimeError):
        send(review.INBOX+'/cd'+suffix)
    send(review.INBOX+'/ab'+suffix)
    with pytest.raises(RuntimeError):
        send(review.INBOX+'/ab'+suffix)


def test_changed_grant_and_receipt_fail_closed(session,monkeypatch):
    app, approval = session
    request = google.httpx.Request('GET',review.INBOX+'?q=in%3Ainbox&maxResults=2',
                                   headers=dict(authorization='Bearer expired-fixture'))
    monkeypatch.setattr(privacy_boundary,'gateway',lambda *a:{})
    with pytest.raises(RuntimeError,match='RECEIPT_INVALID'):
        approval.dispatch(request)
    app.rows['a']['google_connection']['generation']='changed'
    with pytest.raises(RuntimeError,match='AUTH_CHANGED'):
        approval.dispatch(request)


def test_no_extra_slot_for_changed_limit_or_unbounded_query(session):
    app, approval = session
    def inbox(query, limit):
        return review.preflight(app, 'a', 'turn', app.rows['a'], dict(limit=limit, query=query))
    original = approval.approvals[review.INBOX][0]['scope']
    assert original != approval.approvals[review.REFRESH][0]['scope']
    assert inbox('in:inbox is:unread', 50).approvals[review.INBOX][0]['scope'] == original
    for query, limit in [('in:anywhere', 1), ('in:inbox', 51), ('in:inbox', True)]:
        with pytest.raises(RuntimeError, match='PAYLOAD_CHANGED'):
            inbox(query, limit)


def test_device_revocation_stops_before_gateway(session, monkeypatch):
    _, approval = session
    gateway = Mock()
    monkeypatch.setattr(privacy_boundary, 'gateway', gateway)
    monkeypatch.setattr(task_budget, 'ensure_dispatch', Mock(side_effect=RuntimeError('PRIVACY_DEVICE_REVOKED')))
    with pytest.raises(RuntimeError, match='REVOKED'):
        approval.dispatch(google.httpx.Request('GET', review.INBOX))
    gateway.assert_not_called()


def test_unreleased_service_and_background_are_blocked(session):
    app, approval = session
    from guduu_personal.catalog import launch_policy
    with launch_policy.using('personal-v1'):
        with pytest.raises(RuntimeError, match='CONNECTOR_REVIEW_REQUIRED'):
            approval.verify()
    token = task_budget.background_scope.set('investigation')
    try:
        with pytest.raises(RuntimeError, match='CONNECTOR_REVIEW_REQUIRED'):
            review.preflight(app, 'a', 'turn', app.rows['a'], approval.scope)
    finally:
        task_budget.background_scope.reset(token)
