# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Rotation uses the original trust anchor, preserves overlap and survives restart."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import rsa
from joserfc import jwt
from joserfc.jwk import RSAKey

from guduu_editions import Capability, EditionAssembly
from helpers import Harness
from guduu_node_identity.signing_rotation import SigningRotation, OVERLAP
from guduu_node_identity.federation_config import Provider
from guduu_node_identity import federation
from guduu_node_identity.web import create_app
from guduu_node_identity.settings import SettingsError


class RotationTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.engine.dispose)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.rotation = SigningRotation(self.directory.name, self.h.settings.signing_key, self.h.settings.issuer, interval=3600)
        self.provider = Provider('peer', 'Peer', self.h.settings.issuer, 'peer-client', 'x' * 40,
                                 self.h.settings.signing_key.public_key(), True, True)

    def token(self, key, now):
        return jwt.encode({'alg': 'RS256', 'kid': key.thumbprint()},
                          {'iss': self.provider.issuer, 'sub': 'person', 'aud': self.provider.client_id,
                           'nonce': 'nonce', 'iat': now, 'auth_time': now, 'exp': now + 300}, key)

    def verify(self, token, now):
        with patch.object(federation, 'fetch_key_bundle', return_value=self.rotation.bundle(now)):
            return federation.verify(self.provider, token, 'nonce', now)

    def test_rotation_overlap_restart_and_expiry(self):
        now = int(self.h.clock())
        old, old_public = self.rotation.snapshot(now)
        token = self.token(old, now + 3500)
        new, public = self.rotation.snapshot(now + 3600)
        self.assertNotEqual(old.thumbprint(), new.thumbprint())
        self.assertEqual(len(public['keys']), 2)
        self.assertEqual(self.verify(token, now + 3600).subject, 'person')
        self.assertEqual(self.verify(self.token(new, now + 3600), now + 3600).subject, 'person')
        restarted = SigningRotation(self.directory.name, self.h.settings.signing_key, self.h.settings.issuer, interval=3600)
        self.assertEqual(restarted.snapshot(now + 3601)[0].thumbprint(), new.thumbprint())
        self.assertEqual(len(restarted.snapshot(now + 3600 + OVERLAP)[1]['keys']), 1)
        # An old key cannot mint fresh tokens after its overlap has expired.
        with self.assertRaises(ValueError):
            self.verify(self.token(old, now + 4300), now + 4300)
        self.assertNotIn('d', old_public['keys'][0])
        self.assertEqual(Path(self.directory.name, 'signing.json').stat().st_mode & 0o777, 0o600)

    def test_reject_foreign_anchor_and_stale_bundle(self):
        now = int(self.h.clock())
        key, _ = self.rotation.snapshot(now)
        token = self.token(key, now)
        bundle = self.rotation.bundle(now)
        with patch.object(federation, 'fetch_key_bundle', return_value=bundle):
            with self.assertRaises(Exception):
                federation.verify(replace(self.provider, public_key=rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()), token, 'nonce', now)
            with self.assertRaises(ValueError):
                federation.verify(self.provider, token, 'nonce', now + 301)

    def test_directory_and_state_fail_closed(self):
        now = int(self.h.clock())
        self.rotation.snapshot(now)
        with self.assertRaises(SettingsError):
            self.rotation.snapshot(now - 1)
        os.chmod(self.directory.name, 0o755)
        with self.assertRaises(SettingsError):
            SigningRotation(self.directory.name, self.h.settings.signing_key, self.h.settings.issuer)
        os.chmod(self.directory.name, 0o700)
        Path(self.directory.name, 'signing.json').write_text('{broken')
        with self.assertRaises(ValueError):
            self.rotation.snapshot(now)

    def test_real_oidc_tokens_follow_rotation(self):
        self.h.app = create_app(self.h.settings, self.h.engine, EditionAssembly('global', {Capability.IDENTITY_POLICY: self.h.policy, Capability.MESSAGE_DELIVERY: self.h.mailbox}), self.h.clock, signing_rotation=self.rotation)
        self.h.client = self.h.app.test_client()
        code, verifier, _ = self.h.authorize_code('rotation@example.com')
        result = self.h.exchange(code, verifier)
        self.assertEqual(result.status_code, 200, result.json)
        public = self.h.get('/oauth2/jwks').json['keys'][0]
        verified = jwt.decode(result.json['id_token'], RSAKey.import_key(public), algorithms=['RS256'])
        self.assertEqual(verified.header['kid'], public['kid'])
        self.h.clock.advance(3600)
        self.assertNotEqual(self.h.get('/oauth2/jwks').json['keys'][0]['kid'], public['kid'])
        self.assertIn('bundle', self.h.get('/oauth2/signing-keys').json)
