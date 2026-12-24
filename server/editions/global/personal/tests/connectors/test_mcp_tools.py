# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Main AI calls owner MCP tools: read-only directly, others only after device approval."""
import hashlib
import json
import sqlite3
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import httpx

from guduu_personal.connectors import mcp_servers as servers, mcp_tools
from guduu_personal.privacy import privacy_tasks

URL = 'https://mcp.example.org/mcp'
SECRET = 'sk-12345678'


class App:
    ROOT = '/node'

    def __init__(self):
        self.db = sqlite3.connect(':memory:', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('CREATE TABLE turns(actor TEXT, id TEXT, status TEXT, document TEXT)')
        self.db.execute("INSERT INTO turns VALUES('owner','turn','pending','{}')")
        self.doc = {'revision': 'r1', 'mcp_servers': {'s1': dict(
            label='Example', endpoint=URL, key=SECRET, added_at=1, state='connected', error='',
            tools=[dict(name='search', title='', description='Search docs', read_only=True),
                   dict(name='create_issue', title='', description='Create an issue', read_only=False)])}}

    @contextmanager
    def database(self, readonly=False):
        yield self.db

    def account(self, c, actor):
        return json.loads(json.dumps(self.doc))

    def seal(self, actor, key, value):
        return json.dumps(value)

    def unseal(self, actor, key, value):
        return json.loads(value)


def fake_server(answer=None):
    seen = []

    def respond(request):
        body = json.loads(request.content)
        seen.append(body)
        if 'id' not in body:
            return httpx.Response(202)
        if body['method'] == 'initialize':
            result = {'protocolVersion': '2025-06-18', 'serverInfo': {'name': 'Example'}}
        else:
            result = answer or {'content': [{'type': 'text', 'text': 'Found 2 pages, key ' + SECRET}]}
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': result})
    return seen, httpx.MockTransport(respond)


@contextmanager
def network(transport):
    real = httpx.Client

    def client(*args, **kwargs):
        kwargs.pop('transport', None)
        return real(*args, transport=transport, **kwargs)
    with patch.object(mcp_tools.httpx, 'Client', side_effect=client), patch.object(servers, 'resolves_public'):
        yield


class Gateway:
    """Fake local gateway: prepare/approve/consume with single-use receipts."""

    def __init__(self, refuse_read_only=False):
        self.calls, self.cards, self.approved, self.spent = [], {}, set(), set()
        self.refuse_read_only = refuse_read_only

    def __call__(self, operation, body):
        self.calls.append((operation, body))
        if operation == 'prepare':
            if self.refuse_read_only and body['payload'].get('approval') == 'read_only':
                raise RuntimeError('LOCAL_PRIVACY_REVIEW_UNAVAILABLE')
            payload = body['payload']
            digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            card = dict(schema='sovereign-egress-v1', id=str(len(self.calls)), scope=body['scope'], target=body['target'],
                        payload=payload, digest=digest, expires_at=1, review_required=True, cloud_sent=False)
            self.cards[json.dumps([body['target'], payload], sort_keys=True)] = card
            return card
        if operation == 'approve':
            self.approved.add(body['id'])
            return {'schema': 'sovereign-egress-v1', 'approved': True, 'cloud_sent': False}
        card = self.cards[json.dumps([body['target'], body['payload']], sort_keys=True)]
        assert card['id'] in self.approved and card['id'] not in self.spent
        self.spent.add(card['id'])
        return {'schema': 'sovereign-egress-v1', 'id': card['id'], 'digest': card['digest'], 'payload': body['payload'], 'cloud_sent': False}


def guarded(transport):
    original = transport.handle_request

    def handle(request):
        servers.protect(request)
        return original(request)
    transport.handle_request = handle
    return transport


class Calls(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.doc = {}

    def call(self, tool='search', arguments='{"query": "wal"}', server='s1'):
        return mcp_tools.Calls(self.app, 'owner', 'turn', self.doc).call(
            {'server': server, 'tool': tool, 'arguments': arguments})

    def test_read_only_tool_runs_directly_once_and_hides_the_key(self):
        seen, transport = fake_server()
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False), network(transport):
            result = self.call()
            self.assertEqual(self.call(), result, 'checkpointed: no second call')
        self.assertEqual(result['status'], 'ok')
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual([b.get('method') for b in seen], ['initialize', 'notifications/initialized', 'tools/call'])
        self.assertEqual(seen[2]['params'], {'name': 'search', 'arguments': {'query': 'wal'}})
        stored = json.loads(self.app.db.execute('SELECT document FROM turns').fetchone()['document'])
        self.assertEqual(len(stored['mcp_call_results']), 1)

    def test_a_modifying_tool_never_runs_without_a_device_card(self):
        seen, transport = fake_server()
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False), network(transport):
            with self.assertRaisesRegex(ValueError, 'MCP_CONFIRMATION_UNAVAILABLE'):
                self.call('create_issue', '{"title": "x"}')
        self.assertEqual(seen, [])

    def test_unknown_servers_tools_and_bad_arguments_are_refused_before_any_request(self):
        seen, transport = fake_server()
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False), network(transport):
            for args, code in ((dict(server='nope'), 'MCP_SERVER_NOT_CONNECTED'), (dict(tool='delete_all'), 'MCP_TOOL_NOT_LISTED'),
                               (dict(arguments='not json'), 'MCP_ARGUMENTS_NOT_JSON'), (dict(arguments='[1]'), 'MCP_ARGUMENTS_NOT_OBJECT')):
                with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                    self.call(**args)
            self.app.doc['mcp_servers']['s1']['state'] = 'failed'
            with self.assertRaisesRegex(ValueError, 'MCP_SERVER_NOT_CONNECTED'):
                self.call()
        self.assertEqual(seen, [])

    def test_calls_per_turn_are_limited(self):
        seen, transport = fake_server()
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False), network(transport):
            for n in range(mcp_tools.CALLS_PER_TURN):
                self.call(arguments=json.dumps({'query': str(n)}))
            with self.assertRaisesRegex(ValueError, 'MCP_CALL_LIMIT'):
                self.call(arguments='{"query": "more"}')

    def test_under_privacy_a_read_only_call_is_released_by_a_single_use_receipt(self):
        gateway = Gateway()
        seen, transport = fake_server()
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=True), \
                patch('guduu_personal.privacy.privacy_boundary.gateway', side_effect=gateway), \
                patch.object(privacy_tasks, 'preflight_body', side_effect=AssertionError('no device card')), \
                network(guarded(transport)):
            result = self.call()
        self.assertEqual(result['status'], 'ok')
        calls = [b['payload'] for op, b in gateway.calls if op == 'prepare']
        self.assertEqual(calls[0], {'operation': 'mcp.tools_call', 'approval': 'read_only', 'body': seen[2]})
        self.assertEqual([op for op, _ in gateway.calls].count('consume'), 3)
        self.assertNotIn(SECRET, json.dumps(gateway.calls))

    def test_read_only_call_the_gateway_will_not_release_asks_the_device(self):
        gateway = Gateway(refuse_read_only=True)
        seen, transport = fake_server()
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=True), \
                patch('guduu_personal.privacy.privacy_boundary.gateway', side_effect=gateway), \
                patch.object(privacy_tasks, 'preflight_body', side_effect=privacy_tasks.PrivacyPause({'id': 'card'})) as review, \
                network(guarded(transport)):
            with self.assertRaises(privacy_tasks.PrivacyPause):
                self.call(arguments='{"to": "synthetic@example.invalid"}')
        self.assertEqual(review.call_args.args[0]['payload']['approval'], 'device')
        self.assertEqual(seen, [], 'nothing leaves before the owner approves')

    def test_modifying_call_runs_only_with_the_owner_approved_card(self):
        gateway = Gateway()
        seen, transport = fake_server()

        def approved(body, media):
            card = gateway('prepare', body)
            gateway('approve', {'id': card['id']})
            return card
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=True), \
                patch('guduu_personal.privacy.privacy_boundary.gateway', side_effect=gateway), \
                patch.object(privacy_tasks, 'preflight_body', side_effect=approved) as review, \
                network(guarded(transport)):
            result = self.call('create_issue', '{"title": "Fix login"}')
        self.assertEqual(review.call_args.args[0]['payload']['approval'], 'device')
        self.assertEqual(result['status'], 'ok')
        self.assertFalse(result['read_only'])
        self.assertEqual(seen[2]['params']['name'], 'create_issue')

    def test_server_failures_are_reported_and_not_checkpointed(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(503))
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=False), network(transport):
            result = self.call()
        self.assertEqual((result['status'], result['reason']), ('unavailable', 'MCP_UNAVAILABLE'))
        self.assertEqual(self.doc.get('mcp_call_results'), {})


class Offered(unittest.TestCase):
    def test_main_ai_is_offered_mcp_call_only_with_a_connected_server(self):
        import flask
        from guduu_personal.execution import main_ai_tools
        app = App()
        with flask.Flask(__name__).test_request_context('/'):
            session = main_ai_tools.Session(app, 'owner', 'turn', 'thread', {}, 'hi', [], None, None)
            tool = next(t for t in session.tools() if t.name == 'mcp_call')
            self.assertIn('create_issue', tool.description)
            self.assertNotIn(SECRET, tool.description)
            app.doc['mcp_servers'] = {}
            session = main_ai_tools.Session(app, 'owner', 'turn', 'thread', {}, 'hi', [], None, None)
            self.assertNotIn('mcp_call', [t.name for t in session.tools()])


class Listing(unittest.TestCase):
    def test_describe_lists_connected_servers_tools_and_read_only_marks_without_keys(self):
        rows = mcp_tools.describe(App().doc)
        self.assertEqual(rows[0]['server'], 's1')
        self.assertEqual([(t['name'], t['read_only']) for t in rows[0]['tools']], [('search', True), ('create_issue', False)])
        self.assertNotIn(SECRET, json.dumps(rows))


if __name__ == '__main__':
    unittest.main()
