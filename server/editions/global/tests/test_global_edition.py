# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Global edition package: policy, SMTP file checks, mail content and wiring."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from guduu_editions import Capability, CapabilityNotConfigured
from guduu_edition_global import GlobalIdentityPolicy, SmtpConfig, SmtpDelivery, assemble_global_edition
from guduu_edition_global.smtp import SmtpConfigError, build_message

CONFIG = dict(
    host="smtp.example.com",
    port=465,
    security="ssl",
    username="noreply@example.com",
    password="pw-secret",
    sender="noreply@example.com",
)


class GlobalEditionTests(unittest.TestCase):
    def test_policy(self) -> None:
        req = GlobalIdentityPolicy().registration_requirements()
        self.assertTrue(req.require_email)
        self.assertFalse(req.require_phone or req.require_real_name)
        self.assertEqual(req.default_custody, "node")
        self.assertIn("email_code", req.login_factors)

    def test_smtp_config_validation(self) -> None:
        self.assertNotIn("pw-secret", repr(SmtpConfig(**CONFIG)))
        for bad in (
            {"security": "plain"},
            {"port": 0},
            {"host": "bad host"},
            {"sender": "nobody"},
            {"sender_name": "x\r\nBcc: evil@example.com"},
        ):
            with self.subTest(bad=bad), self.assertRaises(SmtpConfigError):
                SmtpConfig(**{**CONFIG, **bad})

    def test_config_file_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "smtp.json"
            path.write_text(json.dumps(CONFIG))
            os.chmod(path, 0o600)
            self.assertEqual(SmtpConfig.from_file(str(path)).host, "smtp.example.com")
            path.write_text(json.dumps({**CONFIG, "extra": 1}))
            with self.assertRaises(SmtpConfigError):
                SmtpConfig.from_file(str(path))
            path.write_text(json.dumps(CONFIG))
            os.chmod(path, 0o644)
            with self.assertRaises(Exception):
                SmtpConfig.from_file(str(path))

    def test_message_content(self) -> None:
        message = build_message(SmtpConfig(**CONFIG), "alice@example.com", "123456", "login")
        self.assertIn("123456", message["Subject"])
        self.assertIn("123456", message.get_content())
        self.assertEqual(message["To"], "alice@example.com")

    def test_ssl_delivery_uses_tls_and_login(self) -> None:
        with mock.patch("smtplib.SMTP_SSL") as smtp_ssl:
            SmtpDelivery(SmtpConfig(**CONFIG)).send_verification("email", "a@example.com", "123456", "login")
        session = smtp_ssl.return_value.__enter__.return_value
        session.login.assert_called_once_with("noreply@example.com", "pw-secret")
        session.send_message.assert_called_once()

    def test_starttls_delivery(self) -> None:
        with mock.patch("smtplib.SMTP") as smtp:
            SmtpDelivery(SmtpConfig(**{**CONFIG, "security": "starttls", "port": 587})).send_verification(
                "email", "a@example.com", "123456", "login"
            )
        session = smtp.return_value.__enter__.return_value
        session.starttls.assert_called_once()
        session.login.assert_called_once()

    def test_sms_is_rejected(self) -> None:
        with self.assertRaises(RuntimeError):
            SmtpDelivery(SmtpConfig(**CONFIG)).send_verification("sms", "+10000000000", "123456", "login")

    def test_assembly(self) -> None:
        edition = assemble_global_edition()
        self.assertTrue(edition.has(Capability.IDENTITY_POLICY))
        with self.assertRaises(CapabilityNotConfigured):
            edition.require(Capability.MESSAGE_DELIVERY)

        class Dev:
            def send_verification(self, channel, to, code, purpose) -> None:
                pass

        self.assertTrue(assemble_global_edition(message_delivery=Dev()).has(Capability.MESSAGE_DELIVERY))
        with self.assertRaises(ValueError):
            assemble_global_edition(smtp_config_path="/x", message_delivery=Dev())


if __name__ == "__main__":
    unittest.main()
