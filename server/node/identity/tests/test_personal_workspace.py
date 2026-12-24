# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The optional workspace routes are off by default and closed without a sign-in."""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from guduu_node_identity import SettingsError, install_schema
from guduu_node_identity.personal_workspace import install_schema as install_workspace, validate
from guduu_node_identity.serve import build_app, load_config
from helpers import Mailbox
from test_serve import ServeTests

OPTIONS = {'matrix_url': 'http://localhost:8008', 'namespace': 'test-node', 'personal_origin': 'http://localhost:8095'}
APP_ROUTES = [('GET', 'people/profile'), ('POST', 'people/search'), ('POST', 'people/numbers'), ('GET', 'workspace?room_id=!a:test'),
              ('POST', 'workspace/channel-ai'), ('POST', 'workspace/join-applications'), ('POST', 'workspace/channel-invite-use'),
              *(('GET', 'workspace/main-ai-' + name) for name in ('authority', 'supervisor', 'connectors')), ('POST', 'workspace/main-ai-harness')]
BUSINESS = ['admin-roles', 'handovers', 'removals', 'delegations', 'chat-audit', 'department-sync', 'private-notes', 'coding-policy', 'agents']


@pytest.fixture
def node():
    case = ServeTests('run'); case.setUp()
    engine = create_engine('sqlite+pysqlite://', poolclass=StaticPool)
    install_schema(engine); install_workspace(engine, case.config['server_name'])
    try:
        yield case, engine
    finally:
        engine.dispose(); case.doCleanups(); case.tearDown()


def test_routes_the_apps_use_exist_and_require_sign_in(node):
    case, engine = node
    app = build_app({**case.config, 'web_client_url': 'https://app.example', 'personal_workspace': OPTIONS}, message_delivery=Mailbox(), engine=engine)
    client = app.test_client()
    for method, path in APP_ROUTES:
        url = '/organizations/api/v1/' + path
        assert client.open(url, method=method, json={} if method == 'POST' else None, headers={'Origin': 'https://app.example'}).status_code == 401, path
        assert client.open(url, method=method, json={} if method == 'POST' else None, headers={'Origin': 'https://evil.example'}).status_code == 403, path
    for name in BUSINESS:
        assert client.get('/organizations/api/v1/workspace/' + name).status_code == 404, name


def test_routes_are_absent_by_default(node):
    case, engine = node
    client = build_app(case.config, message_delivery=Mailbox(), engine=engine).test_client()
    assert client.get('/organizations/api/v1/people/profile').status_code == 404


def test_numbers_are_created_once_and_given_to_accounts(node):
    from sqlalchemy import func, insert, select
    from guduu_node_identity import schema
    from guduu_node_identity.number_pool import pool
    from guduu_node_identity.people import PeopleDirectory
    case, engine = node
    name = case.config['server_name']
    with engine.begin() as conn:
        conn.execute(insert(schema.account).values(address='a', kind='person', custody='node', issuer=name, display_name='Alice', status='active', created_at=1))
        before = conn.execute(select(pool.c.number).order_by(pool.c.position)).scalars().all()
    install_workspace(engine, name)
    number = PeopleDirectory(engine, name).me('a')['number']
    assert number == before[0] and PeopleDirectory(engine, name).me('a')['number'] == number
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(pool)).scalar_one() == len(before) == 10000


def test_configuration_is_explicit(node):
    case, engine = node
    with pytest.raises(SettingsError):
        build_app({**case.config, 'personal_workspace': OPTIONS}, message_delivery=Mailbox(), engine=engine)
    for bad in ({}, {**OPTIONS, 'extra': 'x'}, {**OPTIONS, 'matrix_url': 'http://u:p@localhost'}, {**OPTIONS, 'personal_origin': 'http://localhost/path'}):
        with pytest.raises(SettingsError):
            validate(bad)
    case.config_path.write_text(json.dumps({**case.config, 'personal_workspace': OPTIONS}))
    assert load_config(str(case.config_path))['personal_workspace'] == OPTIONS
