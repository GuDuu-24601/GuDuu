# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-only global ledger. One authoritative file; no independent replicas.

Issues permanently disjoint signed pools to nodes. No payment/renumber/recycle API.
Self-hosted nodes ask for blocks themselves (number_service); block sizes start
small and double so short numbers are not hoarded by nodes that stay small.
SQLite BEGIN IMMEDIATE serializes issuers; UNIQUE(number) covers legacy and pools.

Every batch is also appended to a public log in the same transaction: which node got
which numbers, the authority's signature and the previous entry's hash, so anyone can
check that no number was issued twice and that no entry was changed later. The log
holds no account data.
"""
import base64
import hashlib
import json
import secrets
import sqlite3
import time
from datetime import date, timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from .number_policy import POLICY, reserved_reason, valid_number

FIRST_BLOCK = 20
LARGEST_BLOCK = 1000
BLOCKS_PER_DAY = 3
NEW_NODES_PER_DAY = 100
GENESIS = '0' * 64
FREEZE_SECONDS = 90 * 86400  # Returned numbers wait this long before going out again.


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()

def ordered(conn, numbers, now):
    """Refuse to touch numbers that an open adjustment order (number_orders) still names."""
    marks = ','.join('?' * len(numbers))
    if conn.execute('SELECT 1 FROM registry_order_numbers o JOIN registry_orders r ON r.id=o.order_id '
                    "WHERE r.state='open' AND r.expires>? AND o.number IN (%s) LIMIT 1" % marks, (now, *numbers)).fetchone():
        raise ValueError('NUMBER_IN_ORDER')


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
CREATE TABLE IF NOT EXISTS registry_nodes (node TEXT PRIMARY KEY, key TEXT NOT NULL, enrolled_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS registry_blocks (batch TEXT PRIMARY KEY REFERENCES registry_batches(id), node TEXT NOT NULL,
 size INTEGER NOT NULL, issued_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS registry_log (seq INTEGER PRIMARY KEY, batch TEXT NOT NULL UNIQUE REFERENCES registry_batches(id),
 entry TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS registry_frozen (number TEXT PRIMARY KEY, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS registry_audit (id INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor TEXT NOT NULL,
 action TEXT NOT NULL, detail TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS registry_orders (id TEXT PRIMARY KEY, node TEXT NOT NULL, action TEXT NOT NULL,
 payload TEXT NOT NULL, issued INTEGER NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL,
 decided INTEGER, receipt TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS registry_order_numbers (number TEXT NOT NULL, order_id TEXT NOT NULL REFERENCES registry_orders(id),
 PRIMARY KEY(number, order_id));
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
            payload = self._issue(conn, node, batch, count)
            self._log(conn, batch, int(time.time()), private_key)
        return self._sign(payload, private_key)

    @staticmethod
    def _sign(payload, private_key):
        key = Ed25519PrivateKey.from_private_bytes(private_key)
        return {'payload': payload, 'signature': base64.b64encode(key.sign(canonical(payload))).decode()}

    def issue_block(self, node, key, request, used, now, private_key):
        """One block for a self-hosted node: the first is 20 numbers, each next one twice
        the last (at most 1000), only once 80% of what it holds is used, at most three a
        day. The same request returns the same block."""
        if (not isinstance(request, str) or not 1 <= len(request) <= 64 or type(used) is not int or used < 0
                or not isinstance(key, str) or len(key) != 64):
            raise ValueError('INVALID_REQUEST')
        batch = 'nb-' + hashlib.sha256((node + '\0' + request).encode()).hexdigest()[:40]
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            enrolled = conn.execute('SELECT key FROM registry_nodes WHERE node=?', (node,)).fetchone()
            if enrolled and enrolled[0] != key:
                raise ValueError('KEY_CHANGED')
            old = conn.execute('SELECT node,payload FROM registry_batches WHERE id=?', (batch,)).fetchone()
            if old:
                if old[0] != node: raise ValueError('BATCH_CONFLICT')
                return self._sign(json.loads(old[1]), private_key)
            blocks = conn.execute('SELECT size, issued_at FROM registry_blocks WHERE node=?', (node,)).fetchall()
            # What the node holds now: numbers it returned no longer count, so a node whose
            # unused numbers were all taken back can ask again.
            held = conn.execute('SELECT COUNT(*) FROM registry_numbers WHERE node=?', (node,)).fetchone()[0]
            if used > held: raise ValueError('INVALID_REQUEST')
            if held and used * 5 < held * 4: raise ValueError('NOT_YET_NEEDED')
            if sum(1 for _, at in blocks if at > now - 86400) >= BLOCKS_PER_DAY: raise ValueError('DAILY_LIMIT')
            size = min(FIRST_BLOCK * 2 ** len(blocks), LARGEST_BLOCK)
            if not enrolled:
                # A cap on new nodes a day keeps the short numbers from being drained by
                # many throwaway domains.
                if conn.execute('SELECT COUNT(*) FROM registry_nodes WHERE enrolled_at > ?', (now - 86400,)).fetchone()[0] >= NEW_NODES_PER_DAY:
                    raise ValueError('DAILY_LIMIT')
                conn.execute('INSERT INTO registry_nodes VALUES(?,?,?)', (node, key, now))
            payload = self._issue(conn, node, batch, size)
            conn.execute('INSERT INTO registry_blocks VALUES(?,?,?,?)', (batch, node, size, now))
            self._log(conn, batch, now, private_key)
        return self._sign(payload, private_key)

    def give_kept(self, node, batch, numbers, private_key, now=None):
        """Give numbers kept by hand (a core number, a gift) to one node as their own signed
        batch. Each must be in registry_reserved and never given before; the batch goes into
        the public log like any other. The same call again returns the same batch."""
        if (not isinstance(node, str) or not node or len(node) > 255 or not isinstance(batch, str)
                or not 1 <= len(batch) <= 100 or not isinstance(numbers, list) or not 1 <= len(numbers) <= 100
                or len(set(numbers)) != len(numbers) or not all(valid_number(n) and len(n) >= 5 for n in numbers)):
            raise ValueError('INVALID_BATCH')
        now = int(time.time()) if now is None else now
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            ordered(conn, numbers, now)
            return self._give(conn, node, batch, numbers, private_key, now)

    def _give(self, conn, node, batch, numbers, private_key, now):
        payload = {'version': 1, 'policy': POLICY, 'node': node, 'batch': batch, 'numbers': numbers}
        old = conn.execute('SELECT payload FROM registry_batches WHERE id=?', (batch,)).fetchone()
        if old:
            if json.loads(old[0]) != payload: raise ValueError('BATCH_CONFLICT')
            return self._sign(payload, private_key)
        for number in numbers:
            if conn.execute('SELECT 1 FROM registry_numbers WHERE number=?', (number,)).fetchone():
                raise ValueError('NUMBER_ALREADY_GIVEN')
            if not conn.execute('SELECT 1 FROM registry_reserved WHERE number=?', (number,)).fetchone():
                raise ValueError('NUMBER_NOT_KEPT')
        conn.executemany('DELETE FROM registry_reserved WHERE number=?', [(n,) for n in numbers])
        conn.executemany('INSERT INTO registry_numbers VALUES(?,?,NULL,?)', [(n, node, batch) for n in numbers])
        conn.execute('INSERT INTO registry_batches VALUES(?,?,?)', (batch, node, canonical(payload).decode()))
        self._log(conn, batch, now, private_key)
        return self._sign(payload, private_key)

    def _issue(self, conn, node, batch, count):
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
                    # Numbers kept by hand (core and gift numbers) sit only in registry_reserved;
                    # returned numbers wait in registry_frozen before they can go out again.
                    if conn.execute('SELECT 1 FROM registry_numbers WHERE number=? UNION ALL '
                                    'SELECT 1 FROM registry_reserved WHERE number=? UNION ALL '
                                    'SELECT 1 FROM registry_frozen WHERE number=? AND until>?',
                                    (number, number, number, int(time.time()))).fetchone(): continue
                    conn.execute('INSERT INTO registry_numbers VALUES(?,?,NULL,?)', (number, node, batch))
                    allocated.append(number)
                    if len(allocated) == count: break
                if len(allocated) == count: break
            if len(allocated) != count: raise ValueError('NUMBER_POOL_EXHAUSTED')
            payload = {'version': 1, 'policy': POLICY, 'node': node, 'batch': batch, 'numbers': allocated}
            conn.execute('INSERT INTO registry_batches VALUES(?,?,?)', (batch, node, canonical(payload).decode()))
        return payload

    # --- Operator actions (the admin channel); each is recorded in registry_audit. ---

    KEEP_REASONS = ('core', 'gift')

    @staticmethod
    def _audit(conn, at, actor, action, detail, reason):
        if not isinstance(actor, str) or not 1 <= len(actor) <= 64 or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 200:
            raise ValueError('REASON_REQUIRED')
        conn.execute('INSERT INTO registry_audit(at,actor,action,detail,reason) VALUES(?,?,?,?,?)',
                     (at, actor, action, canonical(detail).decode(), reason.strip()))

    @staticmethod
    def _numbers(numbers, most=100):
        if (not isinstance(numbers, list) or not 1 <= len(numbers) <= most or len(set(numbers)) != len(numbers)
                or not all(valid_number(n) and len(n) >= 5 for n in numbers)):
            raise ValueError('INVALID_NUMBERS')
        return numbers

    def lookup(self, number, now=None):
        """Where one number stands: free, kept (and why), frozen, or held by a node."""
        if not valid_number(number):
            raise ValueError('INVALID_NUMBERS')
        now = int(time.time()) if now is None else now
        with self.connect() as conn:
            held = conn.execute('SELECT node, owner IS NOT NULL, batch FROM registry_numbers WHERE number=?', (number,)).fetchone()
            kept = conn.execute('SELECT reason FROM registry_reserved WHERE number=?', (number,)).fetchone()
            frozen = conn.execute('SELECT until FROM registry_frozen WHERE number=? AND until>?', (number, now)).fetchone()
        if held:
            return {'number': number, 'state': 'held', 'node': held[0], 'batch': held[2], 'legacy': bool(held[1])}
        if kept:
            return {'number': number, 'state': 'kept', 'reason': kept[0]}
        if frozen:
            return {'number': number, 'state': 'frozen', 'until': frozen[0]}
        rule = reserved_reason(number)
        return {'number': number, 'state': 'kept' if rule else 'free', **({'reason': rule} if rule else {})}

    def node_summary(self, node):
        if not isinstance(node, str) or not 1 <= len(node) <= 255:
            raise ValueError('INVALID_REQUEST')
        with self.connect() as conn:
            batches = conn.execute('SELECT b.id, (SELECT COUNT(*) FROM registry_numbers n WHERE n.batch=b.id) FROM registry_batches b '
                                   'WHERE b.node=? AND b.id IN (SELECT batch FROM registry_log) ORDER BY b.rowid', (node,)).fetchall()
            legacy = conn.execute('SELECT COUNT(*) FROM registry_numbers WHERE node=? AND batch IS NULL', (node,)).fetchone()[0]
            enrolled = conn.execute('SELECT enrolled_at FROM registry_nodes WHERE node=?', (node,)).fetchone()
        return {'node': node, 'enrolled_at': enrolled[0] if enrolled else None, 'legacy': legacy,
                'batches': [{'batch': b, 'held': n} for b, n in batches if not b.startswith('return-')],
                'held': sum(n for b, n in batches) + legacy}

    def kept(self, reason=None, after='', limit=100):
        """Kept numbers, five digits first, optionally by reason (core, gift, short, birthday...)."""
        if not isinstance(after, str) or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError('INVALID_REQUEST')
        query, args = 'SELECT number, reason FROM registry_reserved WHERE length(number)>=5 AND (length(number), number) > (?, ?) AND number NOT IN (SELECT number FROM registry_numbers)', [len(after), after]
        if reason is not None:
            query += ' AND reason=?'; args.append(reason)
        with self.connect() as conn:
            rows = conn.execute(query + ' ORDER BY length(number), number LIMIT ?', (*args, limit)).fetchall()
        return [{'number': n, 'reason': r} for n, r in rows]

    def keep(self, numbers, reason, actor, note, now=None):
        """Set free numbers aside by hand, as a core number or as gift stock."""
        self._numbers(numbers)
        if reason not in self.KEEP_REASONS:
            raise ValueError('INVALID_REASON')
        now = int(time.time()) if now is None else now
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            for number in numbers:
                if conn.execute('SELECT 1 FROM registry_numbers WHERE number=?', (number,)).fetchone():
                    raise ValueError('NUMBER_ALREADY_GIVEN')
                if conn.execute('SELECT 1 FROM registry_reserved WHERE number=?', (number,)).fetchone():
                    raise ValueError('NUMBER_ALREADY_KEPT')
            conn.executemany('INSERT INTO registry_reserved VALUES(?,?)', [(n, reason) for n in numbers])
            self._audit(conn, now, actor, 'keep', {'numbers': numbers, 'reason': reason}, note)

    def unkeep(self, numbers, actor, note, now=None):
        """Put numbers kept by hand back into circulation. Numbers the policy rules keep stay kept."""
        self._numbers(numbers)
        now = int(time.time()) if now is None else now
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            ordered(conn, numbers, now)
            for number in numbers:
                row = conn.execute('SELECT reason FROM registry_reserved WHERE number=?', (number,)).fetchone()
                if not row or row[0] not in self.KEEP_REASONS: raise ValueError('NUMBER_NOT_KEPT_BY_HAND')
            conn.executemany('DELETE FROM registry_reserved WHERE number=?', [(n,) for n in numbers])
            self._audit(conn, now, actor, 'unkeep', {'numbers': numbers}, note)

    def give(self, node, batch, numbers, private_key, actor, note, now=None):
        """give_kept with an audit record; the same call again returns the same batch."""
        now = int(time.time()) if now is None else now
        if not isinstance(actor, str) or not 1 <= len(actor) <= 64 or not isinstance(note, str) or not 1 <= len(note.strip()) <= 200:
            raise ValueError('REASON_REQUIRED')  # Checked before anything is given.
        envelope = self.give_kept(node, batch, self._numbers(numbers), private_key, now=now)
        with self.connect() as conn:
            if not conn.execute("SELECT 1 FROM registry_audit WHERE action='give' AND detail=?",
                                (canonical({'node': node, 'batch': batch, 'numbers': numbers}).decode(),)).fetchone():
                self._audit(conn, now, actor, 'give', {'node': node, 'batch': batch, 'numbers': numbers}, note)
        return envelope

    def return_numbers(self, node, numbers, private_key, actor, note, now=None):
        """Take back numbers a node holds but never gave to an account (a deleted test server,
        an unused block). They are frozen for 90 days and the return goes into the public log.
        Only for numbers the node no longer offers: its own pool is not changed from here."""
        self._numbers(numbers, most=1000)
        now = int(time.time()) if now is None else now
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            ordered(conn, numbers, now)
            return self._return(conn, node, numbers, private_key, actor, note, now)

    def _return(self, conn, node, numbers, private_key, actor, note, now):
        until = now + FREEZE_SECONDS
        batch = 'return-' + hashlib.sha256(canonical({'node': node, 'numbers': sorted(numbers)})).hexdigest()[:40]
        if conn.execute('SELECT 1 FROM registry_batches WHERE id=?', (batch,)).fetchone():
            raise ValueError('ALREADY_RETURNED')
        for number in numbers:
            row = conn.execute('SELECT node, owner FROM registry_numbers WHERE number=?', (number,)).fetchone()
            if not row or row[0] != node: raise ValueError('NUMBER_NOT_HELD_BY_NODE')
            if row[1] is not None: raise ValueError('NUMBER_ASSIGNED')
        payload = {'version': 1, 'kind': 'return', 'policy': POLICY, 'node': node, 'batch': batch,
                   'numbers': numbers, 'until': until}
        conn.execute('INSERT INTO registry_batches VALUES(?,?,?)', (batch, node, canonical(payload).decode()))
        conn.executemany('DELETE FROM registry_numbers WHERE number=?', [(n,) for n in numbers])
        conn.executemany('INSERT OR REPLACE INTO registry_frozen VALUES(?,?)', [(n, until) for n in numbers])
        self._log(conn, batch, now, private_key)
        self._audit(conn, now, actor, 'return', {'node': node, 'numbers': numbers, 'until': until}, note)
        return {'batch': batch, 'until': until}

    def audit(self, after=0, limit=100):
        with self.connect() as conn:
            rows = conn.execute('SELECT id, at, actor, action, detail, reason FROM registry_audit WHERE id>? ORDER BY id LIMIT ?',
                                (after, min(max(limit, 1), 500))).fetchall()
        return [{'id': i, 'at': at, 'actor': a, 'action': act, 'detail': json.loads(d), 'reason': r} for i, at, a, act, d, r in rows]

    def _log(self, conn, batch, at, private_key):
        """Append one batch to the public log unless it is already there."""
        if conn.execute('SELECT 1 FROM registry_log WHERE batch=?', (batch,)).fetchone():
            return
        payload = json.loads(conn.execute('SELECT payload FROM registry_batches WHERE id=?', (batch,)).fetchone()[0])
        last = conn.execute('SELECT seq, hash FROM registry_log ORDER BY seq DESC LIMIT 1').fetchone()
        entry = {'version': 1, 'seq': last[0] + 1 if last else 1, 'at': at, 'prev': last[1] if last else GENESIS,
                 'pool': self._sign(payload, private_key)}
        if payload.get('kind') == 'return':
            # Version 2: numbers a node gave back. Issue entries keep version 1 unchanged.
            entry['version'] = 2
            entry['returned'] = entry.pop('pool')
        digest = hashlib.sha256(canonical(entry)).hexdigest()
        conn.execute('INSERT INTO registry_log VALUES(?,?,?,?)', (entry['seq'], batch, canonical(entry).decode(), digest))

    def sync_log(self, private_key):
        """Add batches issued before the log existed, oldest first. Their issue time is
        unknown unless a block record has it, so it is left empty."""
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            missing = conn.execute('SELECT b.id, k.issued_at FROM registry_batches b LEFT JOIN registry_blocks k ON k.batch=b.id '
                                   'WHERE b.id NOT IN (SELECT batch FROM registry_log) ORDER BY b.rowid').fetchall()
            for batch, at in missing:
                self._log(conn, batch, at, private_key)
        return len(missing)

    def log(self, after=0, limit=100):
        """Entries after seq `after`, with each entry's hash, and the current head."""
        with self.connect() as conn:
            rows = conn.execute('SELECT entry, hash FROM registry_log WHERE seq > ? ORDER BY seq LIMIT ?', (after, limit)).fetchall()
            head = conn.execute('SELECT seq, hash FROM registry_log ORDER BY seq DESC LIMIT 1').fetchone()
            totals = conn.execute('SELECT COUNT(DISTINCT node), COUNT(*) FROM registry_numbers WHERE batch IN (SELECT batch FROM registry_log)').fetchone()
        return {'entries': [{**json.loads(entry), 'hash': digest} for entry, digest in rows],
                'head': {'seq': head[0] if head else 0, 'hash': head[1] if head else GENESIS,
                         'nodes': totals[0], 'numbers': totals[1]}}
