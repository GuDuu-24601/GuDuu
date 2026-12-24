# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Gateway not-dispatched attestations and large usage receipts; synthetic gateway only."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import httpx
import receipt_evidence as evidence
from guduu_personal.billing.usage_transport import MeteredCall
from guduu_personal.billing.weekly_usage import Journal

KEY = bytes(range(32))
OWNER = 'a' * 64


def legacy(actor=OWNER, identity='b' * 32, key=KEY, issued=None):
    claims = {'actor': actor, 'id': identity, 'issued': int(time.time()) if issued is None else issued}
    encoded = base64.urlsafe_b64encode(json.dumps(claims, sort_keys=True, separators=(',', ':')).encode()).decode().rstrip('=')
    return encoded + '.' + hmac.new(key, encoded.encode(), hashlib.sha256).hexdigest()


class AttestationTests(unittest.TestCase):
    def test_round_trip_for_legacy_and_r1_credentials(self):
        r1 = evidence.token(KEY, 'dispatch', {'audience': evidence.AUDIENCE, 'actor': OWNER, 'id': 'c' * 32, 'issued': int(time.time())})
        for credential in (legacy(), r1, legacy(issued=int(time.time()) - 3600)):
            envelope = evidence.not_dispatched(KEY, credential, 401)
            self.assertTrue(evidence.verify_not_dispatched(KEY, envelope, credential, 401))

    def test_rejects_forged_rebound_or_mismatched_attestations(self):
        credential = legacy()
        envelope = evidence.not_dispatched(KEY, credential, 409)
        cases = [
            (evidence.not_dispatched(bytes(32), legacy(key=bytes(32)), 409), credential, 409),  # other key
            (envelope, legacy(identity='d' * 32), 409),  # another attempt's credential
            (envelope, credential, 503),  # different HTTP status
            ({**envelope, 'signature': '0' * 64}, credential, 409),
            ({'attestation': {**envelope['attestation'], 'actor': 'e' * 64}, 'signature': envelope['signature']}, credential, 409),
            (evidence.not_dispatched(KEY, credential, 409, now=time.time() - 3600), credential, 409),
            (None, credential, 409),
        ]
        for value, sent, status in cases:
            with self.assertRaises(evidence.EvidenceError):
                evidence.verify_not_dispatched(KEY, value, sent, status)
        with self.assertRaises(evidence.EvidenceError):
            evidence.not_dispatched(KEY, legacy(key=bytes(32)), 409)  # unsigned credential gets nothing
        with self.assertRaises(evidence.EvidenceError):
            evidence.not_dispatched(KEY, credential, 200)


class MeteredReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'GUDUU_REQUIRE_LOCAL_PRIVACY': '0', 'PERSONAL_UNIFIED_USAGE': '0'})
        env.start();self.addCleanup(env.stop)
        self.journal = Journal(Path(self.tmp.name) / 'usage.db');self.journal.install()
        self.config = Path(self.tmp.name) / 'connection.json'
        self.config.write_text(json.dumps({'secret': KEY.hex(), 'endpoint': 'https://gateway.invalid'}))
        self.credential = legacy()

    def call(self, response, verifier=True):
        meter = MeteredCall(self.journal, 'personal', OWNER, task='task', purpose='dialogue', model='google/gemini-3.1-flash-lite')
        if verifier:meter.not_dispatched_verifier = evidence.not_dispatched_verifier(self.config, OWNER)
        client = Mock();client.post.return_value = response
        meter.post(client, 'https://gateway.invalid/chat/completions', headers={'Authorization': 'Bearer ' + self.credential},
                   payload={'model': 'm', 'messages': [{'role': 'user', 'content': 'x'}], 'max_tokens': 100, 'stream': False})
        client.post.assert_called_once()
        return self.journal.read('personal', OWNER)['calls'][0]['status']

    def rejected(self, status=409, envelope=None):
        body = {'error': {'message': 'GuDuu AI unavailable'}, 'usage': {}}
        body['not_dispatched'] = evidence.not_dispatched(KEY, self.credential, status) if envelope is None else envelope
        return httpx.Response(status, json=body)

    def test_authenticated_pre_dispatch_rejection_releases_hold(self):
        self.assertEqual(self.call(self.rejected()), 'released')

    def test_anything_unauthenticated_stays_unknown(self):
        other = evidence.not_dispatched(KEY, legacy(identity='d' * 32), 409)
        for response in (httpx.Response(409, json={'usage': {}}),  # old gateway
                         self.rejected(envelope=other),  # replayed for another attempt
                         self.rejected(envelope={'attestation': {}, 'signature': 'x'}),
                         httpx.Response(503, content=b'not json')):
            self.assertEqual(self.call(response), 'unknown')
            self.journal = Journal(Path(self.tmp.name) / ('usage-' + os.urandom(4).hex() + '.db'));self.journal.install()
        self.assertEqual(self.call(self.rejected(), verifier=False), 'unknown')
        # A successful status never releases, even with an attestation attached.
        body = {'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
                'not_dispatched': evidence.not_dispatched(KEY, self.credential, 409)}
        self.journal = Journal(Path(self.tmp.name) / 'usage-ok.db');self.journal.install()
        self.assertEqual(self.call(httpx.Response(200, json=body)), 'settled')

    def test_long_cjk_reply_usage_is_parsed(self):
        reply = '漢' * 32000  # The largest allowed reply; ASCII-escaped JSON exceeds 100 KB.
        response = httpx.Response(200, content=json.dumps({'choices': [{'message': {'content': reply}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 20, 'total_tokens': 30}}).encode())
        self.assertGreater(len(response.content), 100000)
        self.assertEqual(self.call(response, verifier=False), 'settled')


if __name__ == '__main__':
    unittest.main()
