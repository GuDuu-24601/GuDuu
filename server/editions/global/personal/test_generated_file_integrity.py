# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Persisted output must match its delivery receipt before download."""
import base64
import hashlib
import unittest

from guduu_personal.files.generated_files import verified_bytes


class Integrity(unittest.TestCase):
    def test_text_and_binary_are_checked_against_actual_bytes(self):
        raw='驗收內容'.encode()
        text=dict(content=raw.decode(),size=len(raw),digest=hashlib.sha256(raw).hexdigest())
        self.assertEqual(verified_bytes(text),raw)
        binary=dict(text,content=base64.b64encode(raw).decode(),encoding='base64')
        self.assertEqual(verified_bytes(binary),raw)
        for item in (dict(text,content='changed'),dict(text,size=1),dict(text,digest='0'*64),
                     dict(binary,content='!invalid!'),dict(binary,encoding='unknown'),
                     dict(text,size=True),dict(text,content='')):
            with self.subTest(item=item),self.assertRaises(ValueError):verified_bytes(item)

    def test_excessive_payload_is_rejected_before_decode(self):
        with self.assertRaises(ValueError):
            verified_bytes(dict(content='A'*6000001,encoding='base64',size=4500000,digest='0'*64))
