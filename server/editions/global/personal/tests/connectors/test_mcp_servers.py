# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-added remote MCP servers: validation, handshake, reviewed transport, actions."""
import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import httpx

from guduu_personal.catalog import launch_policy
from guduu_personal.connectors import mcp_connections, mcp_servers as servers

URL = 'https://mcp.example.org/mcp'


def tools_page(names, cursor=None, hints=None):
    result = {'tools': [{'name': n, 'description': 'Does ' + n, 'annotations': (hints or {}).get(n, {})} for n in names]}
    if cursor:
        result['nextCursor'] = cursor
    return result


def server(handler):
    """A fake MCP server answering JSON-RPC; records every request."""
    seen = []

    def respond(request):
        body = json.loads(request.content)
        seen.append((str(request.url), body, dict(request.headers)))
        if 'id' not in body:
            return httpx.Response(202)
        result = handler(body)
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, headers={'Mcp-Session-Id': 'session-1'},
                              json={'jsonrpc': '2.0', 'id': body['id'], 'result': result})
    return seen, httpx.MockTransport(respond)


def standard(body):
    if body['method'] == 'initialize':
        return {'protocolVersion': '2025-06-18', 'serverInfo': {'name': 'Example'}}
    if body['method'] == 'tools/list':
        if not body['params']:
            return tools_page(['search', 'create_issue'], cursor='page-2', hints={'search': {'readOnlyHint': True}})
        return tools_page(['search', 'list_projects'], hints={'list_projects': {'readOnlyHint': True}})
    raise AssertionError(body)


class Validation(unittest.TestCase):
    def test_endpoint_must_be_public_https_without_extras(self):
        self.assertEqual(servers.endpoint(' https://MCP.Example.org/mcp '), URL)
        self.assertEqual(servers.endpoint('https://mcp.example.org'), 'https://mcp.example.org/')
        for bad in ('http://mcp.example.org/mcp', 'https://127.0.0.1/mcp', 'https://10.1.2.3/mcp', 'https://[::1]/mcp',
                    'https://localhost/mcp', 'https://box.local/mcp', 'https://intranet/mcp', 'https://a.internal/x',
                    'https://mcp.example.org/mcp?key=1', 'https://mcp.example.org/mcp#x', 'https://u:p@mcp.example.org/',
                    'https://mcp.example.org:8443/mcp', 'https://mcp.example.org/m cp', 'https://例子.org/mcp', 7, None,
                    'https://mcp.example.org/' + 'a' * 500):
            with self.subTest(bad=bad), self.assertRaises(servers.Unavailable):
                servers.endpoint(bad)

    def test_key_and_label_bounds(self):
        self.assertEqual(servers.key(''), '')
        self.assertEqual(servers.key(None), '')
        self.assertEqual(servers.key('sk-12345678'), 'sk-12345678')
        for bad in ('short', 'has space 123', 'x' * 513, 5):
            with self.subTest(bad=bad), self.assertRaises(servers.Unavailable):
                servers.key(bad)
        self.assertEqual(servers.label('', 'mcp.example.org'), 'mcp.example.org')
        self.assertEqual(servers.label(' Linear ', 'h'), 'Linear')
        with self.assertRaises(servers.Unavailable):
            servers.label('x' * 61, 'h')

    def test_resolved_private_addresses_are_refused(self):
        rows = lambda *ips: [(2, 1, 6, '', (ip, 443)) for ip in ips]
        with patch('guduu_personal.privacy.privacy_boundary.socket.getaddrinfo', return_value=rows('93.184.216.34')):
            servers.resolves_public(URL)
        for ips in (('10.0.0.5',), ('93.184.216.34', '169.254.169.254'), ()):
            with self.subTest(ips=ips), patch('guduu_personal.privacy.privacy_boundary.socket.getaddrinfo', return_value=rows(*ips)):
                with self.assertRaises(servers.Unavailable):
                    servers.resolves_public(URL)


class Handshake(unittest.TestCase):
    def probe(self, handler, secret=''):
        seen, transport = server(handler)
        with httpx.Client(transport=transport) as client:
            return servers.Session(client, URL, secret, 'a' * 64).probe(), seen

    def test_handshake_lists_paginated_tools_with_exact_bodies(self):
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False):
            found, seen = self.probe(standard, 'sk-12345678')
        self.assertEqual(found['name'], 'Example')
        self.assertEqual([t['name'] for t in found['tools']], ['search', 'create_issue', 'list_projects'])
        self.assertEqual([t['read_only'] for t in found['tools']], [True, False, True])
        bodies = [body for _, body, _ in seen]
        self.assertEqual(bodies[0], servers.HANDSHAKE['mcp.initialize'])
        self.assertEqual(bodies[1], servers.HANDSHAKE['mcp.initialized'])
        self.assertEqual(bodies[2], servers.listing(0, ''))
        self.assertEqual(bodies[3], servers.listing(1, 'page-2'))
        self.assertEqual(seen[0][2]['authorization'], 'Bearer sk-12345678')
        self.assertEqual(seen[3][2]['mcp-session-id'], 'session-1')
        self.assertEqual(seen[3][2]['mcp-protocol-version'], '2025-06-18')

    def test_sse_reply_and_bad_tools_are_filtered(self):
        def respond(request):
            body = json.loads(request.content)
            if 'id' not in body:
                return httpx.Response(202)
            result = ({'protocolVersion': '2025-03-26'} if body['method'] == 'initialize'
                      else {'tools': [{'name': 'ok'}, {'name': 'bad name'}, {'name': 'ok'}, 'x', {'name': 'y' * 200}]})
            raw = ('data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
                   'data: ' + json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': result}) + '\n\n')
            return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, text=raw)
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False):
            with httpx.Client(transport=httpx.MockTransport(respond)) as client:
                found = servers.Session(client, URL, '', 'a' * 64).probe()
        self.assertEqual([t['name'] for t in found['tools']], ['ok'])

    def test_auth_protocol_and_size_failures_fail_closed(self):
        cases = [lambda b: httpx.Response(401), lambda b: httpx.Response(302, headers={'Location': 'http://127.0.0.1'}),
                 lambda b: {'protocolVersion': '1999-01-01'},
                 lambda b: httpx.Response(200, json={'jsonrpc': '2.0', 'id': True, 'result': {}}),
                 lambda b: httpx.Response(200, json={'jsonrpc': '2.0', 'id': b.get('id'), 'error': {'code': 1}}),
                 lambda b: httpx.Response(200, content=b'x' * 262145)]
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False):
            for handler in cases:
                with self.subTest(handler=handler), self.assertRaises((servers.Unavailable, ValueError)):
                    self.probe(handler)


class Reviewed(unittest.TestCase):
    def test_each_request_is_prepared_approved_and_consumed_once(self):
        calls, cards, approved, spent = [], {}, set(), set()

        def gateway(operation, body):
            calls.append((operation, body))
            if operation == 'prepare':
                payload = body['payload']
                import hashlib
                digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                card = dict(schema='sovereign-egress-v1', id=str(len(calls)), scope=body['scope'], target=body['target'],
                            payload=payload, digest=digest, expires_at=1, review_required=True, cloud_sent=False)
                cards[json.dumps([body['target'], payload], sort_keys=True)] = card
                return card
            if operation == 'approve':
                approved.add(body['id'])
                return {'schema': 'sovereign-egress-v1', 'approved': True, 'cloud_sent': False}
            card = cards[json.dumps([body['target'], body['payload']], sort_keys=True)]
            self.assertIn(card['id'], approved)
            self.assertNotIn(card['id'], spent)
            spent.add(card['id'])
            return {'schema': 'sovereign-egress-v1', 'id': card['id'], 'digest': card['digest'], 'payload': body['payload'], 'cloud_sent': False}

        seen, transport = server(standard)
        released = []
        original = transport.handle_request

        def guarded(request):
            released.append(servers.protect(request))
            return original(request)
        transport.handle_request = guarded
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=True), \
                patch('guduu_personal.privacy.privacy_boundary.gateway', side_effect=gateway), \
                httpx.Client(transport=transport) as client:
            servers.Session(client, URL, 'sk-12345678', 'b' * 64).probe()
        operations = [b['payload']['operation'] for op, b in calls if op == 'prepare']
        self.assertEqual(operations, ['mcp.initialize', 'mcp.initialized', 'mcp.tools_list', 'mcp.tools_list'])
        self.assertEqual([op for op, _ in calls].count('consume'), 4)
        self.assertTrue(all(r is not None for r in released))
        self.assertTrue(all(b['target'] == URL for op, b in calls if op in ('prepare', 'consume')))
        self.assertNotIn('sk-12345678', json.dumps(calls))

    def test_unmatched_request_is_refused_and_unreviewed_passes_through(self):
        request = httpx.Request('POST', URL, json={'jsonrpc': '2.0', 'id': 9, 'method': 'tools/call', 'params': {}})
        self.assertIsNone(servers.protect(request))
        with servers.reviewing({}), self.assertRaisesRegex(RuntimeError, 'MCP_REVIEW_REQUIRED'):
            servers.protect(request)


class App:
    """Minimal host: one encrypted account document per actor."""
    ROOT = '/node'

    class Rejected(Exception):
        def __init__(self, code, status=400):
            super().__init__(code)
            self.code, self.status = code, status

    def __init__(self):
        self.doc = {'revision': 'r1', 'enabled': True}

    @contextmanager
    def database(self):
        yield None

    def account(self, c, actor):
        return json.loads(json.dumps(self.doc))

    def save(self, c, actor, doc):
        self.doc = doc

    def snapshot(self, c, actor):
        return {'mcp': mcp_connections.projection(self.doc), 'revision': self.doc['revision']}

    def identify(self):
        return 'owner'


class Actions(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.found = {'name': 'Example', 'tools': [{'name': 'search', 'title': '', 'description': '', 'read_only': True}]}

    def call(self, **body):
        return mcp_connections.handle(self.app, 'owner', dict(body, revision=self.app.doc['revision']))

    def add(self, **extra):
        body = dict(action='mcp_add', label='', endpoint=URL, key='sk-12345678', consent=True)
        body.update(extra)
        return self.call(**body)

    def test_add_test_and_remove_keep_the_key_out_of_every_projection(self):
        with patch.object(servers, 'probe', return_value=self.found) as probe:
            snapshot = self.add(label='Example')
            probe.assert_called_once()
        row, = snapshot['mcp']['servers']
        self.assertEqual((row['label'], row['endpoint'], row['state'], row['has_key']), ('Example', URL, 'connected', True))
        self.assertNotIn('sk-12345678', json.dumps(snapshot))
        self.assertEqual(self.app.doc['mcp_servers'][row['id']]['key'], 'sk-12345678')
        self.assertTrue(self.app.doc['mcp_servers'][row['id']]['consent'])
        with patch.object(servers, 'probe', side_effect=servers.Unavailable('MCP_AUTH_REQUIRED')):
            failed = self.call(action='mcp_test', server=row['id'])['mcp']['servers'][0]
        self.assertEqual((failed['state'], failed['error'], failed['tools']), ('failed', 'MCP_AUTH_REQUIRED', self.found['tools']))
        self.assertEqual(self.call(action='mcp_remove', server=row['id'])['mcp']['servers'], [])
        self.assertEqual(self.app.doc['mcp_servers'], {})

    def test_failed_add_saves_nothing(self):
        for error, code in ((servers.Unavailable('MCP_AUTH_REQUIRED'), 'MCP_AUTH_REQUIRED'),
                            (RuntimeError('LOCAL_PRIVACY_REVIEW_UNAVAILABLE'), 'MCP_PRIVACY_REVIEW_UNAVAILABLE'),
                            (httpx.ConnectError('down'), 'MCP_UNAVAILABLE')):
            with self.subTest(code=code), patch.object(servers, 'probe', side_effect=error):
                with self.assertRaises(App.Rejected) as raised:
                    self.add()
                self.assertEqual(raised.exception.code, code)
                self.assertNotIn('mcp_servers', self.app.doc)

    def test_consent_duplicates_limits_and_shape_are_enforced(self):
        with patch.object(servers, 'probe', return_value=self.found) as probe:
            for body, code in ((dict(consent=False), 'CONSENT_REQUIRED'), (dict(endpoint='http://x.org'), 'MCP_ENDPOINT_INVALID'),
                               (dict(key='short'), 'MCP_KEY_INVALID')):
                with self.subTest(code=code), self.assertRaises(App.Rejected) as raised:
                    self.add(**body)
                self.assertEqual(raised.exception.code, code)
            probe.assert_not_called()
            self.add()
            with self.assertRaises(App.Rejected) as raised:
                self.add()
            self.assertEqual(raised.exception.code, 'MCP_SERVER_EXISTS')
            for n in range(servers.LIMIT - 1):
                self.add(endpoint='https://mcp%d.example.org/mcp' % n)
            with self.assertRaises(App.Rejected) as raised:
                self.add(endpoint='https://more.example.org/mcp')
            self.assertEqual(raised.exception.code, 'MCP_SERVER_LIMIT')
        for body in (dict(action='mcp_remove', server='missing'), dict(action='mcp_test', server=['x'])):
            with self.assertRaises(App.Rejected):
                self.call(**body)
        with self.assertRaises(App.Rejected):
            mcp_connections.handle(self.app, 'owner', dict(action='mcp_add', revision='r1', endpoint=URL))
        with self.assertRaises(App.Rejected) as raised:
            mcp_connections.handle(self.app, 'owner', dict(action='mcp_remove', server='x', revision='stale'))
        self.assertEqual(raised.exception.code, 'CHANGED')

    def test_main_ai_sees_status_tool_names_and_how_it_may_call_them(self):
        with patch.object(servers, 'probe', return_value=self.found):
            self.add(label='Example')
        entry = mcp_connections.projection(self.app.doc)['providers'][-1]
        self.assertEqual((entry['id'], entry['available']), ('servers', False))
        self.assertIn('Example (' + URL + ', connected; 1 tools: search)', entry['purpose'])
        self.assertIn('waits for the owner to approve it on the paired device', entry['purpose'])
        self.assertNotIn('sk-12345678', json.dumps(entry))
        from guduu_personal.catalog import capability_catalog
        with launch_policy.using('personal-v1', options=('mcp-servers',)):
            row = next(i for i in capability_catalog.project(dict(self.app.doc, enabled=True))['items'] if i['id'] == 'mcp.servers')
        self.assertEqual((row['state'], row['execution']), ('not_implemented', 'unavailable'))
        self.assertIn('Example', row['purpose'])

    def test_release_gate(self):
        with launch_policy.using('personal-v1'):
            with self.assertRaises(App.Rejected) as raised:
                self.add()
            self.assertEqual(raised.exception.code, launch_policy.ERROR)
        with launch_policy.using('personal-v1', options=('mcp-servers',)):
            self.assertTrue(launch_policy.allowed('connectors', 'mcp'))
            self.assertTrue(launch_policy.allowed('actions', 'mcp_add'))
            self.assertFalse(launch_policy.allowed('actions', 'mcp_connect'))
            self.assertFalse(launch_policy.allowed('actions', 'mcp_query'))


if __name__ == '__main__':
    unittest.main()
