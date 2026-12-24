# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI connector catalog, encrypted connections, adapters and HTTP contract."""
import json
import socket
import pytest
from sqlalchemy import select

from guduu_node_org import main_ai_connectors as module
from guduu_node_org.main_ai_broker import MainAIBroker
from guduu_node_org.main_ai_connectors import MainAIConnectors
from guduu_node_org.main_ai_control_schema import connectors as connector_table
from guduu_node_org.main_ai_escalations import MainAIEscalations
from guduu_node_org.main_ai_supervisor import MainAISupervisor
from guduu_node_org.service import OrgError
from main_ai_control_support import client, environment, headers, snapshot

PATH = '/organizations/api/v1/workspace/main-ai-connectors'


@pytest.fixture
def env():
    env = environment(install=('supervisor', 'connectors'))
    env.membership.set('owner-token', '!mail:test', snapshot('guduu1owner', 'fp-mail'))
    env.membership.set('owner-token', '!bug:test', snapshot('guduu1owner', 'fp-bug'))
    s = env.service
    s.escalations, s.broker, s.supervisor = MainAIEscalations(s), MainAIBroker(s), MainAISupervisor(s)
    env.calls = []

    def imap(cfg, sec, limit=5):
        env.calls.append(('imap', cfg['imap_host'], sec['password']))
        return [dict(category='email', priority='urgent', title='Partner contract needs review',
                     summary='From: partner@example.com', external_ref='imap:uid:77')]

    def gh(cfg, sec, repo=None):
        env.calls.append(('github', repo or cfg.get('default_repo')))
        return dict(repo=repo or cfg.get('default_repo') or 'o/r', summary='GitHub o/r: 1 open (#512 Fix sync).',
                    items=[dict(number=512, title='Fix sync', html_url='https://github.com/o/r/issues/512')])
    s.connectors = MainAIConnectors(s, imap_fetcher=imap, github_fetcher=gh,
                                    mcp_prober=lambda cfg, sec: dict(summary='MCP server reachable (2 tool(s) discovered).'),
                                    rss_fetcher=lambda cfg, limit=5: [])
    s.supervisor.register_adapter('connector.email', s.connectors.supervisor_email_adapter)
    s.broker.register_executor('connector.github', s.connectors.broker_github_executor)
    s.broker.register_executor('connector.email', s.connectors.broker_email_executor)
    return env


def test_catalog_lists_supported_and_planned_services_and_never_returns_secrets(env):
    svc = env.service.connectors
    catalog = svc.read_catalog('owner-token')
    assert (len(catalog['categories']), catalog['total_count'], catalog['supported_count'],
            catalog['connected_count']) == (8, 33, 5, 0)
    saved = svc.connect('owner-token', 'gmail', config={'email': 'owner@gmail.com'},
                        secret={'password': 'super-secret-app-password'})
    gmail = next(s for c in saved['categories'] for s in c['services'] if s['id'] == 'gmail')
    assert gmail['status'] == 'connected' and gmail['last_checked_at'] is None
    assert gmail['last_summary'] == 'Saved; not verified yet.'
    assert 'super-secret-app-password' not in json.dumps(saved)
    with env.engine.connect() as conn:
        assert b'super-secret' not in conn.execute(select(connector_table.c.document)).scalar_one().encode()
    # Another account sees none of it.
    assert module.MainAIConnectors.read_catalog(svc, 'other-token')['connected_count'] == 0
    with pytest.raises(OrgError) as exc:
        svc.connect('owner-token', 'notion', config={}, secret={})
    assert exc.value.code == 'CONNECTOR_UNSUPPORTED'


@pytest.mark.parametrize('config', [
    {'endpoint_url': 'http://example.com/mcp'}, {'endpoint_url': 'https://127.0.0.1/mcp'},
    {'endpoint_url': 'https://localhost/mcp'}, {'endpoint_url': 'https://box.local/mcp'},
    {'endpoint_url': 'https://[::1]/mcp'}, {'endpoint_url': 'https://user:pw@example.com/mcp'},
    {'endpoint_url': 'https://example.com:8443/mcp'}, {'endpoint_url': 'https://example.com/mcp', 'extra': 'x'},
])
def test_connect_rejects_local_targets_and_unknown_fields(env, config):
    with pytest.raises(OrgError):
        env.service.connectors.connect('owner-token', 'mcp_server', config=config, secret={})


def test_editing_requires_the_secret_again_so_credentials_cannot_be_redirected(env):
    svc = env.service.connectors
    svc.connect('owner-token', 'gmail', config={'email': 'owner@gmail.com'}, secret={'password': 'pw-123456'})
    with pytest.raises(OrgError):
        svc.connect('owner-token', 'gmail', config={'email': 'owner@gmail.com', 'imap_host': 'imap.attacker.example'},
                    secret={})
    with pytest.raises(OrgError):
        svc.connect('owner-token', 'gmail', config={'email': 'owner@gmail.com', 'imap_host': '10.0.0.5'},
                    secret={'password': 'pw-123456'})


def test_outbound_checks_refuse_hosts_resolving_to_private_addresses(monkeypatch):
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('10.1.2.3', 443))])
    with pytest.raises(OrgError) as exc:
        module.probe_mcp_server({'endpoint_url': 'https://rebind.example.com/rpc'}, {})
    assert exc.value.code == 'CONNECTOR_CHECK_FAILED'
    with pytest.raises(OrgError):
        module.fetch_imap_unseen(dict(email='a@b.co', imap_host='imap.example.com', imap_port=993), {'password': 'x'})


def test_live_check_failures_do_not_leak_provider_errors(env):
    def boom(cfg, sec):
        raise RuntimeError('401 token ghp_secret rejected')
    env.service.connectors._mcp = boom
    with pytest.raises(OrgError) as exc:
        env.service.connectors.connect('owner-token', 'mcp_server', config={'endpoint_url': 'https://mcp.example.com/rpc'},
                                       secret={'api_key': 'k'}, verify_live=True)
    assert exc.value.code == 'CONNECTOR_CHECK_FAILED' and 'ghp_secret' not in str(exc.value)
    assert env.service.connectors.read_catalog('owner-token')['connected_count'] == 0


def test_connectors_feed_supervisor_scans_and_broker_reads_but_never_send_mail(env):
    s = env.service
    s.connectors.connect('owner-token', 'gmail', config={'email': 'owner@gmail.com'}, secret={'password': 'pw-123456'})
    s.connectors.connect('owner-token', 'github', config={'default_repo': 'o/r'}, secret={'token': 'ghp_1234567890'})  # gitleaks:allow
    s.supervisor.upsert_watch('owner-token', '!mail:test', source_type='connector.email', enabled=True,
                              interval_seconds=300)
    brief = s.supervisor.scan_now('owner-token')['briefing']
    assert brief['open_count'] == 1 and 'Partner contract needs review' in brief['discuss_prompt']

    gh = s.escalations.create('owner-token', '!bug:test', capability='connector.github', request_kind='broker',
                              scope='once', reason='Check open issues')
    s.escalations.resolve('owner-token', '!bug:test', gh['id'], 'approve_once')
    outcome = s.broker.execute('owner-token', '!bug:test', gh['id'])
    assert outcome['status'] == 'executed' and '#512' in outcome['summary']

    mail = s.escalations.create('owner-token', '!mail:test', capability='connector.email', request_kind='broker',
                                scope='once', reason='Reply to partner')
    s.escalations.resolve('owner-token', '!mail:test', mail['id'], 'approve_once')
    with pytest.raises(OrgError) as exc:
        s.broker.execute('owner-token', '!mail:test', mail['id'],
                         params={'operation': 'send_reply', 'to': 'p@example.com', 'subject': 's', 'body': 'b'})
    assert exc.value.code == 'ACTION_UNAVAILABLE'
    checked = s.broker.execute('owner-token', '!mail:test', mail['id'])
    assert checked['status'] == 'executed' and 'Unread emails in owner@gmail.com' in checked['summary']


def test_http_contract_matches_native_client_calls(env):
    http = client(env.service)
    h = headers()
    assert http.get(PATH).status_code == 401
    catalog = http.get(PATH, headers=h).get_json()
    assert isinstance(catalog['categories'], list) and catalog['total_count'] == 33
    service = catalog['categories'][2]['services'][0]
    assert {'id', 'name', 'supported', 'status', 'fields', 'public_config', 'last_summary'} <= set(service)
    assert http.get(PATH, query_string={'x': '1'}, headers=h).status_code == 400

    # HomeModel.connectService always sends verify_live (false from the editor).
    body = {'action': 'connect', 'consent': True, 'connector_id': 'mcp_server',
            'config': {'endpoint_url': 'https://mcp.example.com/rpc'}, 'secret': {'api_key': 'k123'}, 'verify_live': False}
    assert http.post(PATH, json={**body, 'verify_live': 'no'}, headers=h).status_code == 400
    connected = http.post(PATH, json=body, headers=h).get_json()
    assert connected['catalog']['connected_count'] == 1 and 'k123' not in json.dumps(connected)
    tested = http.post(PATH, json={'action': 'test', 'consent': True, 'connector_id': 'mcp_server'}, headers=h).get_json()
    assert tested['ok'] is True and tested['summary'].startswith('MCP server reachable')
    assert tested['catalog']['categories'][7]['services'][0]['last_checked_at'] is not None
    gone = http.post(PATH, json={'action': 'disconnect', 'consent': True, 'connector_id': 'mcp_server'}, headers=h)
    assert gone.get_json()['catalog']['connected_count'] == 0
    missing = http.post(PATH, json={'action': 'test', 'consent': True, 'connector_id': 'mcp_server'}, headers=h)
    assert missing.status_code == 404


def test_http_reports_unavailable_without_tables():
    bare = environment(install=())
    bare.service.connectors = MainAIConnectors(bare.service)
    http = client(bare.service)
    response = http.post(PATH, json={'action': 'disconnect', 'consent': True, 'connector_id': 'github'}, headers=headers())
    assert (response.status_code, response.get_json()['error']) == (503, 'CONNECTORS_UNAVAILABLE')
    # No catalog either, so the native client falls back to its personal connectors and stays grey.
    assert http.get(PATH, headers=headers()).status_code == 503
