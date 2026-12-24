# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from flask import Flask
from sqlalchemy import select, func
from guduu_node_org import schema
from guduu_node_org.service import OrgError
from guduu_node_org.workspace import MatrixWorkspaceVerifier, WorkspaceAssociations, validate_upstream
from guduu_node_org.workspace_web import blueprint


@pytest.fixture
def linked(setup):
    service, owner, member, stranger, agent, identities, clock = setup
    mxid = lambda address: '@' + address + ':node.test'
    room = '!space:node.test'
    def event(kind, content, key=''):
        return {'type':kind, 'state_key':key, 'content':content, 'event_id':'$'+kind+key, 'sender':mxid(owner.subject)}
    events = [event('m.room.create', {'type':'m.space','co.guduu.kind':'organization'}),
              event('m.room.name', {'name':'Existing workspace'}),
              event('m.room.power_levels', {'users':{mxid(owner.subject):100},'state_default':50}),
              event('m.room.member', {'membership':'join'}, mxid(owner.subject)),
              event('m.room.member', {'membership':'join'}, mxid(member.subject))]
    identity = [mxid(owner.subject)]
    joined = [[room]]
    def transport(path, token):
        assert token == 'test-token'
        if path == '/account/whoami': return {'user_id':identity[0]}
        if path == '/joined_rooms': return {'joined_rooms':joined[0]}
        return copy.deepcopy(events)
    verifier = MatrixWorkspaceVerifier(base_url='https://matrix.node.test', server_name='node.test', subject_kind=identities.get, transport=transport)
    associations = WorkspaceAssociations(service, verifier)
    return associations, events, identity, joined, mxid, room, setup


def test_inspection_never_creates_membership_or_association(linked):
    service, events, identity, joined, mxid, room, setup = linked
    result = service.inspect('test-token', room)
    assert result['can_prepare'] and result['member_count'] == 2 and not result['managed']
    with setup[0].engine.connect() as conn:
        for table in [schema.workspace_link, schema.organization, schema.member, schema.delegation]:
            assert conn.scalar(select(func.count()).select_from(table)) == 0


def test_association_idempotent_and_does_not_grant_core_access(linked):
    service, events, identity, joined, mxid, room, setup = linked
    before = service.inspect('test-token', room)
    result = service.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])
    again = service.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])
    assert result['organization_id'] == again['organization_id'] and result['status'] == 'prepared'
    assert not result['managed'] and not result['can_prepare']
    assert setup[0].list_organizations(setup[1]) == []
    with pytest.raises(OrgError, match='NOT_FOUND'):
        setup[0].view(setup[1], result['organization_id'])


def test_member_cannot_prepare_even_if_client_claims_manager(linked):
    service, events, identity, joined, mxid, room, setup = linked
    identity[0] = mxid(setup[2].subject)
    result = service.inspect('test-token', room)
    assert not result['can_prepare']
    with pytest.raises(OrgError, match='FORBIDDEN'):
        service.inspect('test-token', room, prepare=True, fingerprint=result['fingerprint'])


def test_changed_state_requires_new_review_and_unsigned_age_is_ignored(linked):
    service, events, identity, joined, mxid, room, setup = linked
    before = service.inspect('test-token', room)
    events[0]['unsigned'] = {'age':1000}
    assert service.inspect('test-token', room)['fingerprint'] == before['fingerprint']
    events[1]['content']['name'] = 'Renamed'
    with pytest.raises(OrgError, match='WORKSPACE_CHANGED'):
        service.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])


def test_already_prepared_reports_drift_without_overwriting_receipt(linked):
    service, events, identity, joined, mxid, room, setup = linked
    before = service.inspect('test-token', room)
    result = service.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])
    events[1]['content']['name'] = 'Renamed'
    after = service.inspect('test-token', room)
    assert after['changed'] and after['organization_id'] == result['organization_id']


@pytest.mark.parametrize('case', ['left','foreign_identity','disabled_identity','not_organization','unknown_member','demoted'])
def test_fail_closed(linked, case):
    service, events, identity, joined, mxid, room, setup = linked
    before = service.inspect('test-token', room)
    expected = 'FORBIDDEN'
    if case == 'left': joined[0] = []
    if case == 'foreign_identity': identity[0] = identity[0].replace('node.test','evil.test'); expected='IDENTITY_UNAVAILABLE'
    if case == 'disabled_identity': setup[5].pop(setup[1].subject); expected='IDENTITY_UNAVAILABLE'
    if case == 'not_organization': events[0]['content']['type']='m.room'; expected='INVALID_WORKSPACE'
    if case == 'unknown_member': events.append({'type':'m.room.member','state_key':'@unknown:node.test','content':{'membership':'join'}}); expected='MEMBER_IDENTITY_UNRESOLVED'
    if case == 'demoted': events[2]['content']['users'][identity[0]]=0
    with pytest.raises(OrgError, match=expected):
        service.inspect('test-token', room, prepare=True, fingerprint=before['fingerprint'])


def test_revocation_between_state_and_final_membership_check(linked):
    service, events, identity, joined, mxid, room, setup = linked
    original = service.verifier.transport
    def transport(path, token):
        result = original(path, token)
        if path.endswith('/state'): joined[0] = []
        return result
    service.verifier.transport = transport
    with pytest.raises(OrgError, match='FORBIDDEN'): service.inspect('test-token', room)


def test_concurrent_preparations_share_one_id(linked):
    service, events, identity, joined, mxid, room, setup = linked
    before = service.inspect('test-token', room)
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _:service.inspect('test-token',room,prepare=True,fingerprint=before['fingerprint'])['organization_id'], range(2)))
    assert len(set(ids)) == 1


@pytest.mark.parametrize('url', ['http://internal','https://a/path','https://a?x=1','https://user:pw@a','file:///tmp/a','https://a/#x',None])
def test_upstream_is_operator_https_origin_only(url):
    with pytest.raises(ValueError):validate_upstream(url)


def test_http_api_requires_bearer_origin_and_explicit_consent(linked):
    service, events, identity, joined, mxid, room, setup = linked
    app = Flask(__name__); app.register_blueprint(blueprint(service, origin='https://app.node.test'))
    client = app.test_client(); path='/organizations/api/v1/workspace'
    assert client.get(path, query_string={'room_id':room}).status_code == 401
    auth={'Authorization':'Bearer test-token'}
    response=client.get(path, query_string={'room_id':room},headers=auth)
    assert response.status_code == 200 and response.headers['Cache-Control']=='no-store'
    data={'room_id':room,'fingerprint':response.json['fingerprint'],'consent':True}
    assert client.post(path,json=data,headers=auth).status_code == 403
    assert client.post(path,json=data,headers={**auth,'Origin':'https://evil.test'}).status_code == 403
    good={**auth,'Origin':'https://app.node.test'}
    assert client.post(path,json={**data,'consent':False},headers=good).status_code == 400
    assert client.post(path,json=data,headers=good).json['status']=='prepared'
    joined[0]=[]
    assert client.get(path,query_string={'room_id':room},headers=auth).status_code == 403


def test_namespaces_do_not_share_association_ids(linked):
    from guduu_node_org import OrganizationService
    service, events, identity, joined, mxid, room, setup = linked
    other = WorkspaceAssociations(OrganizationService(setup[0].engine, namespace='other-node', subject_kind=setup[5].get), service.verifier)
    fingerprint=service.inspect('test-token',room)['fingerprint']
    first=service.inspect('test-token',room,prepare=True,fingerprint=fingerprint)
    assert other.inspect('test-token',room)['status']=='unlinked'
    second=other.inspect('test-token',room,prepare=True,fingerprint=fingerprint)
    assert first['organization_id']!=second['organization_id']


def test_upstream_redirect_is_not_followed_and_error_body_is_not_exposed():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    hits=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header('Location','/credential-trap')
            self.end_headers()
            self.wfile.write(b'private upstream detail')
    server=HTTPServer(('127.0.0.1',0),Handler)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        verifier=MatrixWorkspaceVerifier(base_url=f'http://127.0.0.1:{server.server_port}',server_name='node.test',subject_kind=lambda _:None)
        with pytest.raises(OrgError,match='WORKSPACE_UNAVAILABLE') as error:
            verifier._get('/account/whoami','test-token')
        assert hits==['/_matrix/client/v3/account/whoami']
        assert 'private' not in str(error.value)
    finally:
        server.shutdown();server.server_close();thread.join()


def test_homeserver_module_resource_uses_same_origin_without_client_prefix():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    hits = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            hits.append((self.path, self.headers.get('Authorization')))
            body = b'{"version": 1}'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        verifier = MatrixWorkspaceVerifier(base_url=f'http://127.0.0.1:{server.server_port}', server_name='node.test', subject_kind=lambda _: None)
        assert verifier._get('/_synapse/client/guduu-direct-privacy?room=%21r%3Anode.test', 'test-token') == {'version': 1}
        verifier._get('/joined_rooms', 'test-token')
        assert hits == [('/_synapse/client/guduu-direct-privacy?room=%21r%3Anode.test', 'Bearer test-token'),
                        ('/_matrix/client/v3/joined_rooms', 'Bearer test-token')]
    finally:
        server.shutdown(); server.server_close(); thread.join()


@pytest.mark.parametrize('operation', ['read', 'power', 'leave'])
def test_upstream_rate_limit_is_not_reported_as_permission_denied(operation):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def respond(self):
            # Drain PUT/POST bodies before closing the socket, otherwise a TCP reset
            # can discard the retry hint and exercise the fallback delay instead.
            self.rfile.read(int(self.headers.get('Content-Length', '0')))
            body = b'{"retry_after_ms":1501,"error":"private upstream detail"}'
            self.send_response(429)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_PUT = do_POST = respond
    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        verifier = MatrixWorkspaceVerifier(base_url=f'http://127.0.0.1:{server.server_port}', server_name='node.test', subject_kind=lambda _: None)
        with pytest.raises(OrgError, match='WORKSPACE_RATE_LIMITED') as error:
            if operation == 'read': verifier._get('/joined_rooms', 'test-token')
            elif operation == 'power': verifier.put_state('test-token', '!org:node.test', 'm.room.power_levels', {})
            else: verifier.leave('test-token', '!org:node.test')
        assert error.value.status == 429 and error.value.retry_after == 2
        assert 'private' not in str(error.value)
    finally: server.shutdown(); server.server_close(); thread.join()


def test_rate_limit_api_preserves_retry_hint_without_private_detail(linked):
    associations, *_ = linked
    def limited(*args): raise OrgError('WORKSPACE_RATE_LIMITED', 429, retry_after=2)
    associations.verifier.verify = limited
    app = Flask(__name__); app.register_blueprint(blueprint(associations, origin='https://app.node.test'))
    response = app.test_client().get('/organizations/api/v1/workspace', query_string={'room_id':'!org:node.test'}, headers={'Authorization':'Bearer test-token'})
    assert response.status_code == 429 and response.headers['Retry-After'] == '2'
    assert response.json == {'error':'WORKSPACE_RATE_LIMITED'}


@pytest.mark.parametrize('status,code,expected', [(403, 'FORBIDDEN', 403), (500, 'WORKSPACE_UNAVAILABLE', 503), (401, 'LOGIN_REQUIRED', 401)])
def test_upstream_read_errors_preserve_authorization_boundary(status, code, expected):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_GET(self):
            body = b'{"error":"private upstream detail"}'
            self.send_response(status)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        verifier = MatrixWorkspaceVerifier(base_url=f'http://127.0.0.1:{server.server_port}', server_name='node.test', subject_kind=lambda _: None)
        with pytest.raises(OrgError, match=code) as error:
            verifier._get('/rooms/test/state', 'test-token')
        assert error.value.status == expected
        assert 'private' not in str(error.value)
    finally:
        server.shutdown(); server.server_close(); thread.join()


def test_account_data_transport_is_own_user_scoped_and_absent_is_none(linked, monkeypatch):
    import io
    import json as jsonlib
    from types import SimpleNamespace
    from urllib.error import HTTPError
    verifier, mxid, setup = linked[0].verifier, linked[4], linked[6]
    user = mxid(setup[3].subject)
    seen = []
    def opened(req, timeout):
        seen.append((req.get_method(), req.full_url, req.headers.get('Authorization'), req.data))
        if req.get_method() == 'GET' and not seen[1:]:
            raise HTTPError(req.full_url, 404, 'absent', {}, io.BytesIO(b'{}'))
        return io.BytesIO(b'{"version": 1}')
    monkeypatch.setattr('guduu_node_org.workspace.build_opener', lambda *args: SimpleNamespace(open=opened))
    assert verifier.read_account_data('own-token', user, 'co.guduu.invite.consent.v1') is None
    assert verifier.read_account_data('own-token', user, 'co.guduu.invite.consent.v1') == {'version': 1}
    verifier.write_account_data('own-token', user, 'co.guduu.invite.consent.v1', {'version': 1, 'rooms': {}})
    path = 'https://matrix.node.test/_matrix/client/v3/user/' + user.replace('@', '%40').replace(':', '%3A') + '/account_data/co.guduu.invite.consent.v1'
    assert [(m, u, a) for m, u, a, _ in seen] == [('GET', path, 'Bearer own-token')] * 2 + [('PUT', path, 'Bearer own-token')]
    assert jsonlib.loads(seen[2][3]) == {'version': 1, 'rooms': {}}
    # Remote or malformed users and kinds are refused before any request.
    for bad_user, kind in (('@x:elsewhere.test', 'co.guduu.invite.consent.v1'), (user, '../m.direct')):
        with pytest.raises(OrgError):
            verifier.write_account_data('own-token', bad_user, kind, {})
    assert len(seen) == 3
    def forbidden(req, timeout):
        raise HTTPError(req.full_url, 403, 'other user', {}, io.BytesIO(b'{}'))
    monkeypatch.setattr('guduu_node_org.workspace.build_opener', lambda *args: SimpleNamespace(open=forbidden))
    with pytest.raises(OrgError, match='APPLICATION_CONSENT_FAILED'):
        verifier.write_account_data('own-token', user, 'co.guduu.invite.consent.v1', {})
