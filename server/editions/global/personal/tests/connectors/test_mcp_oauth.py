# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""OAuth sign-in for owner-added MCP servers: discovery, PKCE, single-use finish, refresh, review."""
import hashlib
import json
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx

from guduu_personal.connectors import mcp_connections, mcp_oauth, mcp_servers as servers
import test_mcp_servers as fixture

URL = 'https://mcp.example.org/mcp'
ISSUER = 'https://auth.example.org'


class Provider:
    """Fake protected resource and authorization server; records every request."""

    def __init__(self, **options):
        self.seen, self.options = [], options

    def __call__(self, request):
        self.seen.append(request)
        path, body = request.url.path, request.content
        if path == '/.well-known/oauth-protected-resource/mcp':
            if self.options.get('no_resource'):
                return httpx.Response(404)
            return httpx.Response(200, json={'resource': URL, 'authorization_servers': [ISSUER], 'scopes_supported': ['read']})
        if path == '/.well-known/oauth-authorization-server':
            meta = {'issuer': ISSUER, 'authorization_endpoint': ISSUER + '/authorize', 'token_endpoint': ISSUER + '/token',
                    'registration_endpoint': ISSUER + '/register', 'code_challenge_methods_supported': ['S256']}
            if self.options.get('no_pkce'):
                meta.pop('code_challenge_methods_supported')
            return httpx.Response(200, json=meta)
        if path == '/register':
            value = {'client_id': 'client-123'}
            if self.options.get('confidential'):
                value.update(client_secret='shh', token_endpoint_auth_method='client_secret_post')
            elif self.options.get('spare_secret'):
                value.update(client_secret='unused-secret', token_endpoint_auth_method='none')
            return httpx.Response(201, json=value)
        if path == '/token':
            form = parse_qs(body.decode())
            if form['grant_type'] == ['refresh_token']:
                return httpx.Response(200, json={'access_token': 'access-2-abcdef', 'refresh_token': 'refresh-2', 'expires_in': 3600, 'token_type': 'Bearer'})
            return httpx.Response(200, json={'access_token': 'access-1-abcdef', 'refresh_token': 'refresh-1', 'expires_in': 3600, 'token_type': 'Bearer'})
        return httpx.Response(404)


@contextmanager
def network(provider):
    real = httpx.Client

    def client(*args, **kwargs):
        kwargs.pop('transport', None)
        return real(*args, transport=httpx.MockTransport(provider), **kwargs)
    with patch.object(mcp_oauth.httpx, 'Client', side_effect=client), patch.object(servers, 'resolves_public'), \
            patch('guduu_personal.privacy.privacy_boundary.required', return_value=False):
        yield


class SignIn(unittest.TestCase):
    def setUp(self):
        self.app = fixture.App()
        self.found = {'name': 'Example', 'tools': [{'name': 'search', 'title': '', 'description': '', 'read_only': True}]}

    def call(self, **body):
        return mcp_connections.handle(self.app, 'owner', dict(body, revision=self.app.doc['revision']))

    def start(self, provider):
        with network(provider):
            return self.call(action='mcp_oauth_start', label='Linear', endpoint=URL, consent=True)

    def test_start_discovers_registers_and_returns_a_pkce_sign_in_link(self):
        provider = Provider()
        response = self.start(provider)
        link = urlsplit(response['mcp_authorization_url'])
        query = {k: v[0] for k, v in parse_qs(link.query).items()}
        self.assertEqual(link.scheme + '://' + link.netloc + link.path, ISSUER + '/authorize')
        pending = self.app.doc['mcp_oauth_pending']
        self.assertEqual(query['client_id'], 'client-123')
        self.assertEqual(query['redirect_uri'], mcp_oauth.CALLBACK)
        self.assertEqual(query['code_challenge_method'], 'S256')
        self.assertEqual(query['code_challenge'], mcp_oauth.challenge(pending['verifier']))
        self.assertEqual((query['state'], query['resource'], query['scope']), (pending['state'], URL, 'read'))
        registration = json.loads(next(r for r in provider.seen if r.url.path == '/register').content)
        self.assertEqual(registration, mcp_oauth.REGISTRATION)
        self.assertNotIn(pending['verifier'], json.dumps(response))
        self.assertNotIn('mcp_servers', self.app.doc)

    def test_finish_exchanges_the_code_once_and_keeps_tokens_out_of_projections(self):
        provider = Provider()
        self.start(provider)
        state = self.app.doc['mcp_oauth_pending']['state']
        verifier = self.app.doc['mcp_oauth_pending']['verifier']
        with network(provider), patch.object(servers, 'probe', return_value=self.found) as probe:
            snapshot = self.call(action='mcp_oauth_finish', state=state, code='code-1')
            with self.assertRaises(fixture.App.Rejected) as again:
                self.call(action='mcp_oauth_finish', state=state, code='code-1')
        self.assertEqual(again.exception.code, 'MCP_OAUTH_ATTEMPT_EXPIRED')
        probe.assert_called_once()
        self.assertEqual(probe.call_args.args[-1], 'access-1-abcdef')
        form = parse_qs(next(r for r in provider.seen if r.url.path == '/token').content.decode())
        self.assertEqual(form['code'], ['code-1'])
        self.assertEqual(form['code_verifier'], [verifier])
        self.assertEqual(form['redirect_uri'], [mcp_oauth.CALLBACK])
        row, = snapshot['mcp']['servers']
        self.assertEqual((row['auth'], row['state']), ('oauth', 'connected'))
        self.assertNotIn('access-1-abcdef', json.dumps(snapshot))
        self.assertNotIn('refresh-1', json.dumps(snapshot))
        self.assertNotIn('mcp_oauth_pending', self.app.doc)

    def test_a_secret_issued_to_a_public_client_is_ignored(self):
        self.start(Provider(spare_secret=True))
        self.assertNotIn('unused-secret', json.dumps(self.app.doc))

    def test_wrong_or_expired_attempts_are_refused_before_any_request(self):
        provider = Provider()
        self.start(provider)
        before = len(provider.seen)
        with network(provider):
            with self.assertRaises(fixture.App.Rejected) as wrong:
                self.call(action='mcp_oauth_finish', state='x' * 43, code='code-1')
            self.app.doc['mcp_oauth_pending']['expires'] = time.time() - 1
            with self.assertRaises(fixture.App.Rejected) as expired:
                self.call(action='mcp_oauth_finish', state=self.app.doc['mcp_oauth_pending']['state'], code='code-1')
        self.assertEqual((wrong.exception.code, expired.exception.code), ('MCP_OAUTH_ATTEMPT_EXPIRED',) * 2)
        self.assertEqual(len(provider.seen), before)

    def test_servers_without_oauth_metadata_pkce_or_public_clients_are_refused(self):
        for options, code in (({'no_resource': True}, 'MCP_OAUTH_UNSUPPORTED'), ({'no_pkce': True}, 'MCP_OAUTH_PKCE_UNSUPPORTED'),
                              ({'confidential': True}, 'MCP_OAUTH_CLIENT_UNSUPPORTED')):
            with self.subTest(code=code), self.assertRaises(fixture.App.Rejected) as raised:
                self.start(Provider(**options))
            self.assertEqual(raised.exception.code, code)
            self.assertNotIn('mcp_oauth_pending', self.app.doc)

    def test_expired_access_is_refreshed_once_and_rotated(self):
        provider = Provider()
        row = dict(label='Linear', endpoint=URL, key='access-1-abcdef', state='connected', tools=[],
                   oauth=dict(client_id='client-123', issuer=ISSUER, token_endpoint=ISSUER + '/token', resource=URL,
                              refresh_token='refresh-1', expires=time.time() - 5))
        self.app.doc['mcp_servers'] = {'s1': row}
        with network(provider):
            self.assertEqual(mcp_oauth.current_key(self.app, 'owner', 's1', row), 'access-2-abcdef')
        saved = self.app.doc['mcp_servers']['s1']
        self.assertEqual((saved['key'], saved['oauth']['refresh_token']), ('access-2-abcdef', 'refresh-2'))
        form = parse_qs(provider.seen[-1].content.decode())
        self.assertEqual((form['grant_type'], form['refresh_token'], form['resource']), (['refresh_token'], ['refresh-1'], [URL]))
        fresh = dict(row, key='access-2-abcdef', oauth=dict(row['oauth'], expires=time.time() + 3600))
        with network(provider):
            self.assertEqual(mcp_oauth.current_key(self.app, 'owner', 's1', fresh), 'access-2-abcdef')
        self.assertEqual(len(provider.seen), 1, 'a fresh token is not refreshed')

    def test_callback_forwards_only_state_and_code(self):
        state = 'a' * 43
        self.assertEqual(mcp_oauth.callback({'state': state, 'code': 'c', 'iss': ISSUER}),
                         mcp_oauth.RETURN + '?state=' + state + '&code=c')
        self.assertIn('error=cancelled', mcp_oauth.callback({'state': state, 'error': 'access_denied'}))
        for bad in ({'state': 'short', 'code': 'c'}, {'state': state, 'code': ''}, {'state': state, 'code': 'x' * 5000}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mcp_oauth.callback(bad)


class Reviewed(unittest.TestCase):
    def test_token_request_is_reviewed_without_credentials_and_released_byte_for_byte(self):
        calls, cards = [], {}

        def gateway(operation, body):
            calls.append((operation, body))
            if operation == 'prepare':
                digest = hashlib.sha256(json.dumps(body['payload'], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                card = dict(schema='sovereign-egress-v1', id=str(len(calls)), scope=body['scope'], target=body['target'],
                            payload=body['payload'], digest=digest, expires_at=1, review_required=True, cloud_sent=False)
                cards[card['id']] = card
                return card
            if operation == 'approve':
                return {'schema': 'sovereign-egress-v1', 'approved': True, 'cloud_sent': False}
            card = next(c for c in cards.values() if c['payload'] == body['payload'])
            return {'schema': 'sovereign-egress-v1', 'id': card['id'], 'digest': card['digest'], 'payload': body['payload'], 'cloud_sent': False}
        provider = Provider()
        transport = httpx.MockTransport(provider)
        original = transport.handle_request

        def guarded(request):
            return original(servers.protect(request) or request)
        transport.handle_request = guarded
        oauth = dict(client_id='client-123', token_endpoint=ISSUER + '/token', resource=URL)
        with patch('guduu_personal.privacy.privacy_boundary.required', return_value=True), \
                patch('guduu_personal.privacy.privacy_boundary.gateway', side_effect=gateway), \
                httpx.Client(transport=transport) as client:
            mcp_oauth.exchange(client, 'b' * 64, oauth, dict(grant_type='refresh_token', refresh_token='refresh-secret'))
        prepared = [b['payload'] for op, b in calls if op == 'prepare']
        self.assertEqual(prepared, [{'operation': 'mcp.oauth_token',
                                     'body': {'grant_type': 'refresh_token', 'client_id': 'client-123', 'resource': URL}}])
        self.assertNotIn('refresh-secret', json.dumps(calls))
        self.assertEqual([op for op, _ in calls].count('consume'), 1)

    def test_a_changed_request_is_refused(self):
        token = mcp_oauth._wire.set(('POST', ISSUER + '/token', b'grant_type=refresh_token', {'content-type': 'application/x-www-form-urlencoded'}, None))
        try:
            with self.assertRaisesRegex(RuntimeError, 'MCP_REVIEW_REQUIRED'):
                mcp_oauth.protect(httpx.Request('POST', ISSUER + '/token', content=b'grant_type=password',
                                                headers={'content-type': 'application/x-www-form-urlencoded'}))
        finally:
            mcp_oauth._wire.reset(token)


if __name__ == '__main__':
    unittest.main()
