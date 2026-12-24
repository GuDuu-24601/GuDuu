# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Directory privacy, allocation and HTTP boundaries."""
from types import SimpleNamespace
from flask import Flask
from sqlalchemy import create_engine, insert, update, select
import pytest
from guduu_node_identity import schema
from guduu_node_identity.people import install, people, PeopleDirectory, ensure_person
from guduu_node_identity.people_web import blueprint

@pytest.fixture
def setup():
    engine = create_engine('sqlite://')
    schema.install_schema(engine)
    with engine.begin() as conn:
        for address, name in [('a', 'Alice'), ('b', 'Same Name'), ('c', 'Same Name')]:
            conn.execute(insert(schema.account).values(address=address, kind='person', custody='node', issuer='test', display_name=name, status='active', created_at=1))
        conn.execute(insert(schema.email).values(address='b', email='private@example.test', verified_at=1))
    from number_helpers import seed_pool
    seed_pool(engine)
    install(engine)
    return engine, PeopleDirectory(engine, 'test')

def test_backfill_stable_unique_and_email_private(setup):
    engine, directory = setup
    before = directory.me('b')
    install(engine)
    assert directory.me('b') == before
    assert before['number'].isdigit() and len(before['number']) == 5
    assert directory.me('c')['number'] != before['number']
    assert directory.search('a', 'private@example.test') == []
    assert len(directory.search('a', 'same')) == 2
    assert directory.search('b', before['number']) == []
    result = directory.search('a', before['number'])[0]
    assert set(result) == {'id', 'name', 'number'}

def test_privacy_revision_and_inactive(setup):
    engine, directory = setup
    profile = directory.me('b'); profile.pop('number')
    updated = directory.save('b', {**profile, 'email_search': True, 'name_search': False})
    assert len(directory.search('a', 'PRIVATE@example.test')) == 1
    assert len(directory.search('a', 'same')) == 1
    with pytest.raises(ValueError, match='PROFILE_CHANGED'):
        directory.save('b', profile)
    updated.pop('number'); directory.save('b', {**updated, 'email_search': False})
    assert directory.search('a', 'private@example.test') == []
    with engine.begin() as conn:
        conn.execute(update(schema.account).where(schema.account.c.address == 'b').values(status='disabled'))
    assert directory.search('a', '@b:test') == []
    assert directory.search('a', '@b:remote') == []

def test_no_email_opt_in_without_verified_email_and_no_wildcards(setup):
    engine, directory = setup
    data = directory.me('c'); data.pop('number')
    with pytest.raises(ValueError, match='VERIFIED_EMAIL_REQUIRED'):
        directory.save('c', {**data, 'email_search': True})
    assert directory.search('a', '%%') == []
    with pytest.raises(ValueError): directory.search('a', '')
    directory.allowed = lambda address: address != 'b'
    assert directory.search('a', '@b:test') == []

def test_http_auth_origin_rate_and_no_email_response(setup):
    engine, directory = setup
    verifier = SimpleNamespace(server_name='test', account=lambda token: 'a')
    app = Flask(__name__); app.register_blueprint(blueprint(engine, verifier, {'https://app.test'}, clock=lambda: 100))
    client = app.test_client(); path='/organizations/api/v1/people/search'
    headers={'Origin':'https://app.test', 'Authorization':'Bearer fake'}
    assert client.post(path,json={'query':'same'}).status_code == 403
    assert client.post(path,json={'query':'same'},headers={'Origin':'https://app.test'}).status_code == 401
    assert client.post(path,json={'query':'same'},headers={**headers,'Origin':'https://other.test'}).status_code == 403
    response=client.post(path,json={'query':'same'},headers=headers)
    assert response.status_code == 200 and len(response.json['people']) == 2
    assert response.headers['Cache-Control'] == 'no-store'
    assert b'private@example' not in response.data
    assert client.post(path,json={'query':'same','address':'b'},headers=headers).status_code == 400
    for _ in range(29): response=client.post(path,json={'query':'same'},headers=headers)
    assert response.status_code == 429

def test_new_account_number_hook_uses_signed_pool(setup):
    engine, directory=setup
    with engine.begin() as conn:
        conn.execute(insert(schema.account).values(address='d', kind='person', custody='node', issuer='test', display_name='New', status='active', created_at=1))
        result=ensure_person(conn,'d','New')
    assert len(result['number']) == 5
    assert result['number'] not in [directory.me(a)['number'] for a in ('a','b','c')]


def test_introduction_is_separate_versioned_and_bounded(setup):
    engine, directory = setup
    before = directory.me('a')
    assert directory.introduction('a') == {'bio': '', 'revision': 0}
    assert directory.save_introduction('a', {'bio': 'Hello\nWorld', 'revision': 0}) == {'bio': 'Hello\nWorld', 'revision': 1}
    assert directory.me('a') == before
    with pytest.raises(ValueError, match='PROFILE_CHANGED'):
        directory.save_introduction('a', {'bio': 'stale', 'revision': 0})
    for data in ({'bio': 'a' * 281, 'revision': 1}, {'bio': 'x\x00', 'revision': 1}, {'bio': '', 'revision': True}):
        with pytest.raises(ValueError): directory.save_introduction('a', data)
    assert directory.save_introduction('a', {'bio': '', 'revision': 1})['revision'] == 2


def test_introduction_http_self_only_and_local_read(setup):
    engine, directory = setup
    app = Flask(__name__)
    app.register_blueprint(blueprint(engine, SimpleNamespace(server_name='test', account=lambda token: 'a'), {'https://app.test'}))
    client = app.test_client(); path = '/organizations/api/v1/people/introduction'
    headers = {'Origin': 'https://app.test', 'Authorization': 'Bearer fake'}
    assert client.post(path, json={'bio': 'Hi', 'revision': 0}, headers=headers).status_code == 200
    assert client.post(path, json={'bio': 'Hi', 'revision': 1, 'address': 'b'}, headers=headers).status_code == 400
    assert client.post(path + '/read', json={'user_id': '@a:test'}, headers=headers).json == {'bio': 'Hi'}
    assert client.post(path + '/read', json={'user_id': '@a:foreign'}, headers=headers).status_code == 400
    assert client.post(path + '/read', json={'user_id': '@a:test'}).status_code == 403

def test_security_self_only_and_no_diagnostics(setup):
    engine, _ = setup
    with engine.begin() as conn:
        conn.execute(insert(schema.event), [dict(subject='b',kind='login',ok=True,created_at=10,ip_hash='secret',detail='private'), dict(subject='a',kind='login',ok=True,created_at=11,ip_hash='',detail=''), dict(subject='b',kind='code',ok=False,created_at=12,ip_hash='',detail='')])
    app=Flask(__name__); app.register_blueprint(blueprint(engine, SimpleNamespace(server_name='test',account=lambda token:'b'), {'https://app.test'},clock=lambda:100))
    client=app.test_client(); headers={'Origin':'https://app.test','Authorization':'Bearer fake'}
    result=client.get('/organizations/api/v1/people/security',headers=headers)
    assert result.json == dict(email='private@example.test',email_verified=True,login_method='email_code')
    assert result.headers['Cache-Control']=='no-store'
    assert client.get('/organizations/api/v1/people/security?address=a',headers=headers).status_code==400
    result=client.post('/organizations/api/v1/people/security/history',json={'before':None},headers=headers)
    assert len(result.json['rows'])==1
    assert set(result.json['rows'][0])=={'id','kind','ok','created_at'}
    assert b'secret' not in result.data and b'private' not in result.data
    assert client.post('/organizations/api/v1/people/security/history',json={'before':None,'address':'a'},headers=headers).status_code==400
    assert client.post('/organizations/api/v1/people/security/history',json={'before':True},headers=headers).status_code==400

def test_security_rejects_anonymous_inactive_and_changed_identity(setup):
    engine, _ = setup
    owner=['a']; app=Flask(__name__)
    app.register_blueprint(blueprint(engine,SimpleNamespace(server_name='test',account=lambda token:owner[0]),{'https://app.test'},clock=lambda:100))
    client=app.test_client(); path='/organizations/api/v1/people/security'; headers={'Origin':'https://app.test','Authorization':'Bearer fake'}
    assert client.get(path).status_code==401
    assert client.get(path,headers={**headers,'Origin':'https://evil.test'}).status_code==403
    assert client.get(path,headers=headers).json['login_method']=='external_or_unknown'
    with engine.begin() as conn: conn.execute(update(schema.account).where(schema.account.c.address=='a').values(status='disabled'))
    assert client.get(path,headers=headers).status_code==403
    calls=iter(['b','c']); app2=Flask('changed')
    app2.register_blueprint(blueprint(engine,SimpleNamespace(server_name='test',account=lambda token:next(calls)),{'https://app.test'},clock=lambda:100))
    assert app2.test_client().get(path,headers=headers).status_code==401


def test_number_batch_exact_only_private_and_authorized(setup):
    engine, directory = setup
    app = Flask(__name__); app.register_blueprint(blueprint(engine, SimpleNamespace(server_name='test', account=lambda token: 'a'), {'https://app.test'}))
    client=app.test_client(); headers={'Origin':'https://app.test','Authorization':'Bearer fake'}
    path='/organizations/api/v1/people/numbers'
    assert client.post(path,json={'ids':['@b:test']}).status_code==403
    response=client.post(path,json={'ids':['@a:test','@b:test','@b:foreign','@unknown:test']},headers=headers)
    assert response.status_code==200 and len(response.json['people'])==2
    assert all(set(row)=={'id','number'} for row in response.json['people'])
    assert b'private@example' not in response.data and b'Same Name' not in response.data
    for ids in ([], ['@a:test']*101, 'all', [12]):
        assert client.post(path,json={'ids':ids},headers=headers).status_code==400
    with engine.begin() as conn: conn.execute(update(schema.account).where(schema.account.c.address=='b').values(status='disabled'))
    assert client.post(path,json={'ids':['@b:test']},headers=headers).json=={'people':[]}


def test_unset_registration_name_uses_allocated_number(setup):
    engine, directory = setup
    with engine.begin() as conn:
        conn.execute(insert(schema.account).values(address='new', kind='person', custody='node',
            issuer='test', display_name='', status='active', created_at=2))
        person = ensure_person(conn, 'new', '')
        assert person['nickname'] == person['number']
        assert conn.execute(select(schema.account.c.display_name).where(schema.account.c.address == 'new')).scalar_one() == person['number']
    assert directory.me('new')['number'] == person['number']
    assert directory.me('a')['nickname'] == 'Alice'
