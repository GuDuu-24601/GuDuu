# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise stored draft attachment policy using only runtime dependencies."""
import base64
import hashlib
import json
import sqlite3
import unittest
from contextlib import closing
from types import SimpleNamespace

from guduu_personal.connectors import gmail_attachments


class StoredDraftTests(unittest.TestCase):
    def test_selection_and_send_reload_apply_same_policy(self):
        raw = b'synthetic attachment'
        item = dict(id='a'*32, original=base64.b64encode(raw).decode(),
                    size=len(raw), digest=hashlib.sha256(raw).hexdigest())
        api = SimpleNamespace(unseal=lambda owner, key, value: json.loads(value), Rejected=ValueError)
        with closing(sqlite3.connect(':memory:')) as db:
            db.row_factory = sqlite3.Row
            db.execute('CREATE TABLE attachments(actor, thread, turn_id, id PRIMARY KEY, document)')
            for fields, blocked in [
                ({'name': 'ordinary.txt'}, False),
                ({'name': 'r.wav', 'privacy_av': True}, True),
                ({'name': 'r.png', 'privacy_reviewed': True}, True),
                ({'name': 'Reviewed-image.png', 'kind': 'image', 'image': 'data:image/png;base64,AAAA'}, True),
                ({'name': 'Reviewed-office.pdf', 'kind': 'text', 'source_format': 'docx'}, True),
            ]:
                with self.subTest(fields=fields):
                    record = {**item, **fields}
                    selected = [{k: record[k] for k in gmail_attachments.FIELDS}]
                    db.execute('REPLACE INTO attachments VALUES(?,?,?,?,?)',
                               ('owner', 'thread', 'turn', item['id'], json.dumps(record)))
                    args = api, db, 'owner', {'thread': 'thread', 'id': 'turn'}, selected
                    if blocked:
                        self.assertEqual(gmail_attachments.available([record]), [])
                        with self.assertRaisesRegex(ValueError, 'FILE_UNAVAILABLE'):
                            gmail_attachments.load(*args)
                    else:
                        self.assertEqual(gmail_attachments.available([record]), selected)
                        self.assertEqual(gmail_attachments.load(*args), [(selected[0], raw)])
