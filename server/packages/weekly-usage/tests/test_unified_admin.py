# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed unified-accounting transport: opt-in, signature, replay and error mapping."""
import hashlib
import hmac
import json
import os
import secrets
import stat
import tempfile
import time
import unittest
from pathlib import Path

from flask import Flask

from guduu_usage.journal import UsageError
from guduu_usage.unified_admin import DOMAIN, PATH, install_security, mount

OWNER = 'a' * 64
AUDIENCE = 'https://admin.example.test'


class UnifiedAdminContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key = b'k' * 32
        self.config = self.root / 'config.json'
        self.write_config(unified_accounting=True)
        self.nonces = self.root / 'usage-accounting-auth.sqlite3'
        install_security(self.nonces)
        self.calls = []
        self.result = {'version': 1, 'ok': True}
        app = Flask(__name__)

        def handler(action, body):
            self.calls.append((action, body))
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

        mount(app, str(self.config), self.nonces, handler)
        self.client = app.test_client()

    def write_config(self, **extra):
        self.config.write_text(json.dumps({'secret': self.key.hex(), 'audience': AUDIENCE, **extra}))
        self.config.chmod(0o600)

    def body(self, **change):
        return {'action': 'unified_reconcile', 'administrator': '7', 'ledger': 'unified', 'scope': 'personal',
                'source': 'platform', 'owner': OWNER, 'change': {'owner': OWNER, 'action': 'accept_overrun', **change}}

    def send(self, data, *, key=None, nonce=None, stamp=None, headers=None):
        raw = json.dumps(data).encode()
        stamp = stamp or str(int(time.time()))
        nonce = nonce or secrets.token_hex(16)
        message = '\n'.join([DOMAIN, AUDIENCE, 'POST', PATH, stamp, nonce, hashlib.sha256(raw).hexdigest()])
        sent = {'Content-Type': 'application/json', 'X-GuDuu-Usage-Time': stamp, 'X-GuDuu-Usage-Nonce': nonce,
                'X-GuDuu-Usage-Signature': hmac.new(key or self.key, message.encode(), hashlib.sha256).hexdigest()}
        sent.update(headers or {})
        return self.client.post(PATH, data=raw, headers=sent)

    def test_install_security_is_owner_only(self):
        mode = stat.S_IMODE(os.stat(self.nonces).st_mode)
        self.assertEqual(mode, 0o600)
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.nonces)
        with self.assertRaises(ValueError):
            install_security(link)

    def test_signed_request_reaches_handler(self):
        response = self.send(self.body(id='b' * 32))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, self.result)
        self.assertEqual([action for action, _ in self.calls], ['unified_reconcile'])

    def test_opt_in_signature_and_browser_boundaries(self):
        self.assertEqual(self.send(self.body(), key=b'x' * 32).status_code, 403)
        self.assertEqual(self.send(self.body(), headers={'Origin': AUDIENCE}).status_code, 403)
        self.client.set_cookie('session', 'x')
        self.assertEqual(self.send(self.body()).status_code, 403)
        self.client.delete_cookie('session')
        self.assertEqual(self.send(self.body(), stamp=str(int(time.time()) - 120)).status_code, 403)
        self.write_config(unified_accounting=False)
        self.assertEqual(self.send(self.body()).status_code, 403)
        self.config.chmod(0o644)
        self.write_config(unified_accounting=True)
        self.config.chmod(0o644)
        self.assertEqual(self.send(self.body()).status_code, 403)
        self.assertEqual(self.calls, [])

    def test_replayed_nonce_is_rejected_before_handler(self):
        nonce = secrets.token_hex(16)
        self.assertEqual(self.send(self.body(), nonce=nonce).status_code, 200)
        replay = self.send(self.body(), nonce=nonce)
        self.assertEqual((replay.status_code, replay.json), (400, {'error': 'REPLAYED_REQUEST'}))
        self.assertEqual(len(self.calls), 1)

    def test_shape_and_owner_binding(self):
        bad = self.body()
        bad['change']['owner'] = 'c' * 64
        self.assertEqual(self.send(bad).status_code, 400)
        extra = {**self.body(), 'unexpected': 1}
        self.assertEqual(self.send(extra).status_code, 400)
        self.assertEqual(self.calls, [])

    def test_missing_nonce_store_is_not_initialized(self):
        self.nonces.unlink()
        response = self.send(self.body())
        self.assertEqual((response.status_code, response.json), (503, {'error': 'ACCOUNTING_NOT_INITIALIZED'}))

    def test_conflicts_map_to_409(self):
        for code in ('RECONCILIATION_CHANGED', 'DUPLICATE_RECEIPT', 'RESERVATION_NOT_FOUND'):
            self.result = UsageError(code)
            self.assertEqual(self.send(self.body()).status_code, 409, code)
        self.result = UsageError('INVALID_RECEIPT')
        self.assertEqual(self.send(self.body()).status_code, 400)


if __name__ == '__main__':
    unittest.main()
