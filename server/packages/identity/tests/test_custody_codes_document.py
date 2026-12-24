# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""托管加密、主密鑰文件、驗證碼與身份文檔。"""

from __future__ import annotations

import dataclasses
import os
import tempfile
import unittest
from pathlib import Path

from guduu_identity import (
    CodeError,
    CustodialKeyring,
    CustodyError,
    DocumentError,
    IdentityDocument,
    challenge_key,
    code_digest,
    code_matches,
    generate_account_key,
    generate_code,
    load_master_key,
    normalize_email,
)

HMAC_KEY = b"k" * 32


class CustodyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.keyring = CustodialKeyring(os.urandom(32), version=1)
        self.key = generate_account_key()

    def test_seal_and_open_roundtrip(self) -> None:
        sealed = self.keyring.seal(self.key)
        self.assertNotIn(self.key.private_key, sealed.ciphertext)
        self.assertEqual(self.keyring.open(sealed), self.key)

    def test_tampering_version_and_address_swap_fail(self) -> None:
        sealed = self.keyring.seal(self.key)
        tampered = dataclasses.replace(sealed, ciphertext=bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:])
        with self.assertRaises(CustodyError):
            self.keyring.open(tampered)
        with self.assertRaises(CustodyError):
            CustodialKeyring(os.urandom(32), version=2).open(sealed)
        with self.assertRaises(CustodyError):
            CustodialKeyring(os.urandom(32), version=1).open(sealed)
        other = generate_account_key()
        with self.assertRaises(CustodyError):
            self.keyring.open(dataclasses.replace(sealed, address=other.address))

    def test_private_key_is_not_in_repr(self) -> None:
        self.assertNotIn(self.key.private_key.hex(), repr(self.key))
        self.assertNotIn("private", repr(self.keyring).lower())

    def test_rejects_bad_master_key_and_version(self) -> None:
        with self.assertRaises(CustodyError):
            CustodialKeyring(b"short", version=1)
        with self.assertRaises(CustodyError):
            CustodialKeyring(os.urandom(32), version=0)


class MasterKeyFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "master.key"
        self.path.write_bytes(os.urandom(32))
        os.chmod(self.path, 0o600)

    def tearDown(self) -> None:
        self.dir.cleanup()

    def test_valid_file_loads(self) -> None:
        self.assertEqual(len(load_master_key(str(self.path))), 32)

    def test_rejections(self) -> None:
        with self.assertRaises(CustodyError):
            load_master_key("relative/master.key")
        link = Path(self.dir.name) / "link.key"
        link.symlink_to(self.path)
        with self.assertRaises(CustodyError):
            load_master_key(str(link))
        os.chmod(self.path, 0o644)
        with self.assertRaises(CustodyError):
            load_master_key(str(self.path))
        os.chmod(self.path, 0o600)
        self.path.write_bytes(os.urandom(33))
        with self.assertRaises(CustodyError):
            load_master_key(str(self.path))
        with self.assertRaises(CustodyError):
            load_master_key(str(Path(self.dir.name) / "missing.key"))


class CodeTests(unittest.TestCase):
    def test_normalize_email(self) -> None:
        self.assertEqual(normalize_email("  Alice@Example.COM "), "alice@example.com")
        for bad in ("", "alice", "a@b", "a b@example.com", "x" * 250 + "@example.com"):
            with self.subTest(bad=bad), self.assertRaises(CodeError):
                normalize_email(bad)

    def test_challenge_key_is_stable_and_purpose_bound(self) -> None:
        a = challenge_key(HMAC_KEY, "register", "Alice@example.com")
        self.assertEqual(a, challenge_key(HMAC_KEY, "register", "alice@example.com"))
        self.assertNotEqual(a, challenge_key(HMAC_KEY, "login", "alice@example.com"))
        self.assertNotIn("alice", a)
        with self.assertRaises(CodeError):
            challenge_key(HMAC_KEY, "reset", "alice@example.com")  # type: ignore[arg-type]
        with self.assertRaises(CodeError):
            challenge_key(b"short", "register", "alice@example.com")

    def test_code_matching(self) -> None:
        code = generate_code()
        self.assertRegex(code, r"^[0-9]{6}$")
        challenge = challenge_key(HMAC_KEY, "register", "alice@example.com")
        digest = code_digest(HMAC_KEY, challenge, code)
        self.assertNotIn(code, digest)
        self.assertTrue(code_matches(HMAC_KEY, challenge, code, digest))
        wrong = f"{(int(code) + 1) % 1_000_000:06d}"
        self.assertFalse(code_matches(HMAC_KEY, challenge, wrong, digest))
        for bad in ("12345", "1234567", "12345a", None):
            with self.subTest(bad=bad):
                self.assertFalse(code_matches(HMAC_KEY, challenge, bad, digest))  # type: ignore[arg-type]


class DocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.owner = generate_account_key().address
        self.agent = generate_account_key().address

    def test_valid_documents(self) -> None:
        IdentityDocument(self.owner, "person", "node", "node.example", "阿夏")
        IdentityDocument(self.agent, "ai", "node", "node.example:8448", controller=self.owner)

    def test_invalid_documents(self) -> None:
        cases = [
            dict(address="guduu1invalid", kind="person", custody="node", issuer="node.example"),
            dict(address=self.owner, kind="alien", custody="node", issuer="node.example"),
            dict(address=self.owner, kind="person", custody="bank", issuer="node.example"),
            dict(address=self.owner, kind="person", custody="node", issuer="Node Example"),
            dict(address=self.agent, kind="ai", custody="node", issuer="node.example"),
            dict(address=self.owner, kind="person", custody="node", issuer="node.example", controller=self.owner),
            dict(address=self.owner, kind="person", custody="node", issuer="node.example", display_name="a\nb"),
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(DocumentError):
                IdentityDocument(**case)


if __name__ == "__main__":
    unittest.main()
