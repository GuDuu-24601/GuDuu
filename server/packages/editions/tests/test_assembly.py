# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""版本包裝配：顯式裝配、失敗關閉、不可變更、只用標準庫。"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

from guduu_editions import (
    Capability,
    CapabilityNotConfigured,
    EditionAssembly,
    EditionError,
    RegistrationRequirements,
)
from guduu_editions.interfaces import PROTOCOLS


class _Policy:
    def registration_requirements(self) -> RegistrationRequirements:
        return RegistrationRequirements(
            require_email=True,
            require_phone=False,
            require_real_name=False,
            login_factors=frozenset({"passkey", "email_code"}),
            default_custody="node",
        )


class _Delivery:
    def __init__(self) -> None:
        self.sent = []

    def send_verification(self, channel, to, code, purpose) -> None:
        self.sent.append((channel, to, purpose))


class EditionAssemblyTests(unittest.TestCase):
    def test_every_capability_has_a_protocol(self) -> None:
        self.assertEqual(set(PROTOCOLS), set(Capability))

    def test_configured_capability_is_returned(self) -> None:
        delivery = _Delivery()
        edition = EditionAssembly(
            "global",
            {Capability.IDENTITY_POLICY: _Policy(), Capability.MESSAGE_DELIVERY: delivery},
        )
        self.assertIs(edition.require(Capability.MESSAGE_DELIVERY), delivery)
        self.assertEqual(
            edition.configured(),
            frozenset({Capability.IDENTITY_POLICY, Capability.MESSAGE_DELIVERY}),
        )

    def test_missing_capability_fails_closed(self) -> None:
        edition = EditionAssembly("global", {Capability.IDENTITY_POLICY: _Policy()})
        self.assertFalse(edition.has(Capability.PAYMENT_GATEWAY))
        with self.assertRaises(CapabilityNotConfigured) as caught:
            edition.require(Capability.PAYMENT_GATEWAY)
        self.assertEqual(caught.exception.code, "EDITION_CAPABILITY_NOT_CONFIGURED")

    def test_wrong_implementation_is_rejected(self) -> None:
        with self.assertRaises(EditionError) as caught:
            EditionAssembly("global", {Capability.MESSAGE_DELIVERY: _Policy()})
        self.assertEqual(caught.exception.code, "EDITION_IMPLEMENTATION_MISMATCH")

    def test_none_and_unknown_keys_are_rejected(self) -> None:
        with self.assertRaises(EditionError) as caught:
            EditionAssembly("global", {Capability.IDENTITY_POLICY: None})
        self.assertEqual(caught.exception.code, "EDITION_IMPLEMENTATION_MISSING")
        with self.assertRaises(EditionError) as caught:
            EditionAssembly("global", {"identity_policy": _Policy()})
        self.assertEqual(caught.exception.code, "EDITION_CAPABILITY_UNKNOWN")

    def test_edition_id_is_validated(self) -> None:
        for bad in ("", "Global", "1global", "a" * 40, None):
            with self.subTest(bad=bad), self.assertRaises(EditionError):
                EditionAssembly(bad, {})

    def test_assembly_is_immutable(self) -> None:
        edition = EditionAssembly("global", {})
        with self.assertRaises(EditionError):
            edition._implementations = {}  # type: ignore[misc]
        with self.assertRaises(TypeError):
            edition._implementations[Capability.IDENTITY_POLICY] = _Policy()  # type: ignore[index]

    def test_package_imports_only_standard_library(self) -> None:
        root = Path(__file__).resolve().parents[1] / "guduu_editions"
        allowed = set(sys.stdlib_module_names)
        for path in root.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                else:
                    continue
                for name in names:
                    with self.subTest(file=path.name, module=name):
                        self.assertIn(name.split(".")[0], allowed)


if __name__ == "__main__":
    unittest.main()
