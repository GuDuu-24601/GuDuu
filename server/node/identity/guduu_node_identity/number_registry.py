# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-only global ledger. One authoritative file; no independent replicas.

Issues permanently disjoint signed pools to nodes. No payment/renumber/recycle API.
SQLite BEGIN IMMEDIATE serializes issuers; UNIQUE(number) covers legacy and pools.
"""
import base64
import json
import secrets
import sqlite3
from datetime import date, timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from .number_policy import POLICY, reserved_reason, valid_number


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()

class NumberRegistry:
    def __init__(self, path):
        self.path = str(path)

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute('PRAGMA foreign_keys=ON')
        return conn

    def install(self):
        with self.connect() as conn:
            conn.executescript('''
CREATE TABLE IF NOT EXISTS registry_policy (id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS registry_numbers (number TEXT PRIMARY KEY, node TEXT NOT NULL, owner TEXT, batch TEXT,
 UNIQUE(node,owner), CHECK(owner IS NOT NULL OR batch IS NOT NULL));
CREATE TABLE IF NOT EXISTS registry_reserved (number TEXT PRIMARY KEY, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS registry_batches (id TEXT PRIMARY KEY, node TEXT NOT NULL, payload TEXT NOT NULL);
''')
            conn.execute('INSERT OR IGNORE INTO registry_policy VALUES(1,?)', (POLICY,))
            if conn.execute('SELECT version FROM registry_policy').fetchone()[0] != POLICY:
                raise ValueError('POLICY_CHANGED')
            # Materialize short/5-digit special numbers and all birthday inventory.
            rows = [(str(n), reserved_reason(str(n))) for n in range(10, 100000) if reserved_reason(str(n))]
            day = date(1900, 1, 1)
            while day < date(2100, 1, 1):
                for value in (day.strftime('%y%m%d'), day.strftime('%Y%m%d')):
                    if valid_number(value): rows.append((value, reserved_reason(value)))
                day += timedelta(days=1)
            conn.executemany('INSERT OR IGNORE INTO registry_reserved VALUES(?,?)', rows)

    def register_legacy(self, node, rows):
        if not isinstance(node, str) or not node or len(node) > 255:
            raise ValueError('INVALID_NODE')
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            for row in rows:
                if set(row) != {'number', 'address'} or not valid_number(row['number']) or not row['address']:
                    raise ValueError('INVALID_LEGACY')
                old = conn.execute('SELECT node,owner,batch FROM registry_numbers WHERE number=?', (row['number'],)).fetchone()
                if old and old[0] == node and old[1] == row['address']: continue
                if old and old[0] == node and old[1] is None and old[2] is not None:
                    conn.execute('UPDATE registry_numbers SET owner=? WHERE number=?', (row['address'], row['number']))
                    continue
                if old: raise ValueError('LEGACY_NUMBER_CONFLICT')
                conn.execute('INSERT INTO registry_numbers VALUES(?,?,?,NULL)', (row['number'], node, row['address']))

    def issue(self, node, batch, count, private_key):
        if not isinstance(node, str) or not node or len(node) > 255 or not isinstance(batch, str) or not 1 <= len(batch) <= 100 or type(count) is not int or not 1 <= count <= 10000:
            raise ValueError('INVALID_BATCH')
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            old = conn.execute('SELECT node,payload FROM registry_batches WHERE id=?', (batch,)).fetchone()
            if old:
                payload = json.loads(old[1])
                if old[0] != node or len(payload['numbers']) != count: raise ValueError('BATCH_CONFLICT')
            else:
                allocated = []
                for width in range(5, 13):
                    # Five digits has only 90k possibilities; shuffle all free candidates
                    # there. Wider spaces use bounded random probes and explicit exhaustion.
                    candidates = list(range(10 ** (width-1), 10 ** width)) if width == 5 else None
                    if candidates is not None: secrets.SystemRandom().shuffle(candidates)
                    for _ in range(len(candidates) if candidates is not None else count * 100):
                        number = str(candidates.pop() if candidates is not None else 10 ** (width-1) + secrets.randbelow(9 * 10 ** (width-1)))
                        reason = reserved_reason(number)
                        if reason:
                            conn.execute('INSERT OR IGNORE INTO registry_reserved VALUES(?,?)', (number, reason))
                            continue
                        if conn.execute('SELECT 1 FROM registry_numbers WHERE number=?', (number,)).fetchone(): continue
                        conn.execute('INSERT INTO registry_numbers VALUES(?,?,NULL,?)', (number, node, batch))
                        allocated.append(number)
                        if len(allocated) == count: break
                    if len(allocated) == count: break
                if len(allocated) != count: raise ValueError('NUMBER_POOL_EXHAUSTED')
                payload = {'version': 1, 'policy': POLICY, 'node': node, 'batch': batch, 'numbers': allocated}
                conn.execute('INSERT INTO registry_batches VALUES(?,?,?)', (batch, node, canonical(payload).decode()))
        key = Ed25519PrivateKey.from_private_bytes(private_key)
        return {'payload': payload, 'signature': base64.b64encode(key.sign(canonical(payload))).decode()}
