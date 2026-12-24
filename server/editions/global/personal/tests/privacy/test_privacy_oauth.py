# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import subprocess
import sys
import unittest
from unittest.mock import patch

import httpx
from guduu_personal.privacy import privacy_boundary
from guduu_personal.privacy import privacy_http
from guduu_personal.privacy import privacy_oauth
from guduu_personal.connectors import google_connection
from guduu_personal.connectors import x_connection


class CallbackBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.requests = []

        def receive(request):
            self.requests.append(request)
            return httpx.Response(200, json={})

        client = privacy_http.Client
        for target, value in [(privacy_boundary, {'required': lambda: True}),
                              (privacy_http, {'Client': lambda **kw: client(
                                  transport=httpx.MockTransport(receive), **kw)})]:
            self.enter_patch(target, value)

    def enter_patch(self, target, value):
        patcher = patch.multiple(target, **value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_claimed_token_and_identity(self):
        for provider, module in [('google', google_connection), ('x', x_connection)]:
            cfg = dict(client_id='fixture', client_secret='secret',
                       redirect_uri='https://app.guduu.co'+module.CALLBACK)
            with patch.object(module, 'config', return_value=cfg):
                privacy_oauth.exchange(module.call, provider, cfg, 'code +/', 'verifier')
                privacy_oauth.identity(module.call, provider, 'fixture-access')
            token, profile = self.requests[-2:]
            self.assertIn(b'code=code+%2B%2F', token.content)
            self.assertEqual('authorization' in token.headers, provider == 'x')
            self.assertEqual(b'client_secret=' in token.content, provider == 'google')
            self.assertEqual(profile.headers['authorization'], 'Bearer fixture-access')
            self.assertEqual(profile.content, b'')
            self.assertFalse(profile.url.query)

    def test_unconfigured_root_emits_only_schema_once(self):
        # Start with the production worker's empty root logging configuration.
        probe = """
import httpx
from guduu_personal.privacy import privacy_oauth
url = 'https://api.x.com/2/users/me'
headers = {'authorization': 'Bearer fixture-sensitive-value'}
with privacy_oauth._permit('GET', url, headers, {}):
    privacy_oauth.protected_request(httpx.Request('GET', url, headers=headers))
"""
        result = subprocess.run([sys.executable, '-c', probe], capture_output=True,
                                text=True, check=True)
        self.assertEqual(result.stderr.splitlines(), [
            'oauth_dispatch method=GET host=api.x.com path=/2/users/me '
            'headers=authorization,host fields=',
        ])

    def test_scope_rejects_changed_method_target_or_body(self):
        url = 'https://api.x.com/2/users/me'
        for method, target, body in [('POST',url,b''), ('GET',url+'?extra=1',b''), ('GET',url,b'other')]:
            with privacy_oauth._permit('GET', url, {}, {}):
                with self.assertRaisesRegex(RuntimeError, 'OAUTH_CHANGED'):
                    privacy_boundary.protect(httpx.Request(method,target,content=body))

    def test_credentials_and_scope_are_single_use(self):
        url = 'https://api.x.com/2/users/me'
        with privacy_oauth._permit('GET', url, {'authorization':'Bearer fixture'}, {}):
            request = httpx.Request('GET',url,headers={'Authorization':'Bearer fixture','Cookie':'external=1'})
            cleaned = privacy_boundary.protect(request)
            self.assertNotIn('cookie',cleaned.headers)
            self.assertIsNone(privacy_oauth.protected_request(request))
        with privacy_oauth._permit('GET',url,{'authorization':'Bearer fixture'},{}):
            with self.assertRaisesRegex(RuntimeError,'OAUTH_CHANGED'):
                privacy_boundary.protect(httpx.Request('GET',url))

if __name__ == '__main__':
    unittest.main()
