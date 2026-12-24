# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""配置與密鑰文件校驗；存儲層的原子性。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from guduu_identity import CustodialKeyring, generate_account_key
from guduu_node_identity import IdentitySettings, SettingsError, install_schema
from guduu_node_identity.schema import SchemaError
from guduu_node_identity.store import EmailTaken, IdentityStore, StoredCode

from helpers import REDIRECT_URI, SIGNING_KEY, make_settings


class SettingsTests(unittest.TestCase):
    def test_rejects_insecure_or_malformed_values(self) -> None:
        small_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        cases = [
            dict(issuer="http://id.node.example"),
            dict(issuer="https://id.node.example/"),
            dict(issuer="https://id.node.example/path"),
            dict(issuer="https://user:pw@id.node.example"),
            dict(server_name="Node Example"),
            dict(master_key=b"short"),
            dict(master_key_version=0),
            dict(signing_key=small_key),
            dict(trusted_proxy_count=5),
        ]
        for case in cases:
            with self.subTest(case=list(case)), self.assertRaises(SettingsError):
                make_settings(**case)
        self.assertEqual(make_settings(issuer="http://localhost:8080").issuer, "http://localhost:8080")

    def test_repr_hides_secrets(self) -> None:
        text = repr(make_settings())
        self.assertNotIn("master_key=", text)
        self.assertNotIn("signing_key=", text)

    def test_from_files_enforces_file_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            master = root / "master.key"
            master.write_bytes(os.urandom(32))
            signing = root / "signing.pem"
            signing.write_bytes(
                SIGNING_KEY.private_bytes(
                    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
                )
            )
            secret = root / "client.secret"
            secret.write_text("z" * 48)
            for path in (master, signing, secret):
                os.chmod(path, 0o600)
            kwargs = dict(
                issuer="https://id.node.example",
                server_name="node.example",
                master_key_path=str(master),
                master_key_version=1,
                signing_key_path=str(signing),
                client_id="mas",
                client_secret_path=str(secret),
                redirect_uris=(REDIRECT_URI,),
            )
            settings = IdentitySettings.from_files(**kwargs)
            self.assertEqual(settings.client.client_id, "mas")
            os.chmod(secret, 0o644)
            with self.assertRaises(SettingsError):
                IdentitySettings.from_files(**kwargs)
            os.chmod(secret, 0o600)
            secret.write_text("short")
            with self.assertRaises(SettingsError):
                IdentitySettings.from_files(**kwargs)
            secret.write_text("z" * 48)
            signing.write_text("not a key")
            with self.assertRaises(SettingsError):
                IdentitySettings.from_files(**kwargs)


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite+pysqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
        )

    def test_store_refuses_missing_schema(self) -> None:
        with self.assertRaises(SchemaError):
            IdentityStore(self.engine)

    def test_duplicate_email_rolls_back_whole_account(self) -> None:
        install_schema(self.engine)
        store = IdentityStore(self.engine)
        keyring = CustodialKeyring(os.urandom(32), 1)
        first, second = generate_account_key(), generate_account_key()
        store.create_account(
            address=first.address, issuer="node.example", display_name="a", email="a@example.com",
            sealed=keyring.seal(first), now=1,
        )
        with self.assertRaises(EmailTaken):
            store.create_account(
                address=second.address, issuer="node.example", display_name="a", email="a@example.com",
                sealed=keyring.seal(second), now=2,
            )
        self.assertIsNone(store.account_by_address(second.address))
        self.assertIsNone(store.sealed_key(second.address))
        self.assertEqual(keyring.open(store.sealed_key(first.address)), first)

    def test_oauth_code_claim_is_single_use(self) -> None:
        install_schema(self.engine)
        store = IdentityStore(self.engine)
        key = generate_account_key()
        store.create_account(
            address=key.address, issuer="node.example", display_name="a", email="b@example.com",
            sealed=CustodialKeyring(os.urandom(32), 1).seal(key), now=1,
        )
        stored = StoredCode("h" * 64, "mas", key.address, REDIRECT_URI, "openid", None, 1, "c" * 43, "S256")
        store.put_oauth_code(stored, expires_at=100)
        self.assertIsNone(store.claim_oauth_code("h" * 64, "other", now=10))
        self.assertIsNotNone(store.claim_oauth_code("h" * 64, "mas", now=10))
        self.assertIsNone(store.claim_oauth_code("h" * 64, "mas", now=10))

    def test_rate_window_resets(self) -> None:
        install_schema(self.engine)
        store = IdentityStore(self.engine)
        self.assertEqual([store.hit_rate("k", 60, 120 + i) for i in range(3)], [1, 2, 3])
        self.assertEqual(store.hit_rate("k", 60, 180), 1)


if __name__ == "__main__":
    unittest.main()
