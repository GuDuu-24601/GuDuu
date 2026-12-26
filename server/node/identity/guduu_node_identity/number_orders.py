# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Number adjustment orders for self-hosted servers.

GuDuu cannot change a self-hosted server's database, so a change to its numbers is an
order the authority signs for that one server. Its administrator accepts or refuses it,
and the server signs a receipt with the key it enrolled with. Nothing in the ledger
changes until that receipt arrives.

Two kinds only:
  return  numbers the server holds but never gave to an account; on acceptance they are
          returned (public log 'returned' entry, frozen for 90 days).
  give    numbers GuDuu keeps (core, gift, good numbers); on acceptance they are given to
          the server as their own signed batch, and its administrator picks the account.

An order is open for 30 days. A refused, expired or cancelled order leaves every number
as it was. A server that already applied a return offline may still send its receipt
later; a gift can only be accepted while the order is open.
"""
import base64
import hashlib
import json
import secrets
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .number_policy import POLICY
from .number_registry import canonical, ordered

ORDER_SECONDS = 30 * 86400
ACTIONS = {'return': 1000, 'give': 100}  # The most numbers one order may name.
DECISIONS = ('accept', 'refuse')
RECEIPT_KEYS = {'version', 'kind', 'order', 'node', 'digest', 'decision', 'reason', 'time'}
MAX_SKEW = 300


def digest(order):
    """The order payload's fingerprint, which the receipt repeats."""
    return hashlib.sha256(canonical(order)).hexdigest()


def _key(conn, node):
    row = conn.execute('SELECT key FROM registry_nodes WHERE node=?', (node,)).fetchone()
    if not row:
        # Only servers that enrolled their own key can receive orders; GuDuu's own
        # servers are changed through their private channels instead.
        raise ValueError('NODE_NOT_ENROLLED')
    return row[0]


def create(registry, node, action, numbers, private_key, actor, note, now=None):
    """Sign a new order for one enrolled server; returns the signed order (also a file to hand over)."""
    if action not in ACTIONS:
        raise ValueError('INVALID_ACTION')
    registry._numbers(numbers, most=ACTIONS[action])
    if not isinstance(actor, str) or not 1 <= len(actor) <= 64 or not isinstance(note, str) or not 1 <= len(note.strip()) <= 200:
        raise ValueError('REASON_REQUIRED')
    now = int(time.time()) if now is None else now
    with registry.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        _key(conn, node)
        ordered(conn, numbers, now)
        for number in numbers:
            row = conn.execute('SELECT node, owner, batch FROM registry_numbers WHERE number=?', (number,)).fetchone()
            if action == 'give':
                if row:
                    raise ValueError('NUMBER_ALREADY_GIVEN')
                if not conn.execute('SELECT 1 FROM registry_reserved WHERE number=?', (number,)).fetchone():
                    raise ValueError('NUMBER_NOT_KEPT')
            else:
                if not row or row[0] != node or row[2] is None:
                    raise ValueError('NUMBER_NOT_HELD_BY_NODE')
                if row[1] is not None:
                    raise ValueError('NUMBER_ASSIGNED')
        ident = 'ord-' + secrets.token_hex(12)
        payload = {'version': 1, 'kind': 'number-order', 'id': ident, 'node': node, 'action': action,
                   'numbers': numbers, 'issued': now, 'expires': now + ORDER_SECONDS, 'policy': POLICY}
        conn.execute('INSERT INTO registry_orders(id,node,action,payload,issued,expires,state) VALUES(?,?,?,?,?,?,?)',
                     (ident, node, action, canonical(payload).decode(), now, now + ORDER_SECONDS, 'open'))
        conn.executemany('INSERT INTO registry_order_numbers VALUES(?,?)', [(n, ident) for n in numbers])
        registry._audit(conn, now, actor, 'order', {'order': ident, 'node': node, 'action': action, 'numbers': numbers}, note)
    return registry._sign(payload, private_key)


def _state(row, now):
    return 'expired' if row['state'] == 'open' and row['expires'] <= now else row['state']


def _rows(conn, query, args):
    conn.row_factory = lambda cursor, values: {c[0]: v for c, v in zip(cursor.description, values)}
    return conn.execute(query, args).fetchall()


def listing(registry, node=None, after='', limit=100, now=None):
    """Orders newest first, with their state: open, accepted, refused, cancelled or expired."""
    if not isinstance(after, str) or type(limit) is not int or not 1 <= limit <= 200 or not (node is None or isinstance(node, str)):
        raise ValueError('INVALID_REQUEST')
    now = int(time.time()) if now is None else now
    query = 'SELECT * FROM registry_orders WHERE (? = \'\' OR issued < (SELECT issued FROM registry_orders WHERE id=?))'
    args = [after, after]
    if node is not None:
        query += ' AND node=?'; args.append(node)
    with registry.connect() as conn:
        rows = _rows(conn, query + ' ORDER BY issued DESC, id LIMIT ?', (*args, limit))
    return [{'id': r['id'], 'node': r['node'], 'action': r['action'], 'numbers': json.loads(r['payload'])['numbers'],
             'issued': r['issued'], 'expires': r['expires'], 'state': _state(r, now), 'decided': r['decided'],
             'result': json.loads(r['result']) if r['result'] else None} for r in rows]


def cancel(registry, ident, actor, note, now=None):
    """Withdraw an order nobody answered yet. A return the server already applied offline
    may still be reported afterwards."""
    now = int(time.time()) if now is None else now
    with registry.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT state, expires FROM registry_orders WHERE id=?', (ident,)).fetchone()
        if not row:
            raise ValueError('ORDER_NOT_FOUND')
        if row[0] != 'open':
            raise ValueError('ORDER_CLOSED')
        conn.execute("UPDATE registry_orders SET state='cancelled', decided=? WHERE id=?", (now, ident))
        registry._audit(conn, now, actor, 'order-cancel', {'order': ident}, note)
    return {'order': ident, 'state': 'cancelled'}


def for_node(registry, node, key, private_key, now=None):
    """What a server collects with its own signed request: its open orders, and the signed
    batches of gifts it accepted (to install, again if needed) during the last 30 days."""
    now = int(time.time()) if now is None else now
    with registry.connect() as conn:
        if _key(conn, node) != key:
            raise ValueError('KEY_CHANGED')
        rows = _rows(conn, "SELECT * FROM registry_orders WHERE node=? AND ((state='open' AND expires>?) "
                           "OR (state='accepted' AND action='give' AND decided>?)) ORDER BY issued, id",
                     (node, now, now - ORDER_SECONDS))
    return {'orders': [registry._sign(json.loads(r['payload']), private_key) for r in rows if r['state'] == 'open'],
            'pools': [json.loads(r['result'])['pool'] for r in rows if r['state'] == 'accepted']}


def signed_receipt(node_key, order, decision, reason='', now=None):
    """Server side: the answer to one order, signed with the server's raw Ed25519 key."""
    payload = {'version': 1, 'kind': 'number-order-receipt', 'order': order['id'], 'node': order['node'],
               'digest': digest(order), 'decision': decision, 'reason': reason, 'time': int(time.time() if now is None else now)}
    key = Ed25519PrivateKey.from_private_bytes(node_key)
    return {'payload': payload, 'signature': base64.b64encode(key.sign(canonical(payload))).decode()}


def _check_receipt(envelope):
    if (not isinstance(envelope, dict) or set(envelope) != {'payload', 'signature'} or not isinstance(envelope['payload'], dict)
            or not isinstance(envelope['signature'], str)):
        raise ValueError('INVALID_REQUEST')
    payload = envelope['payload']
    if (set(payload) != RECEIPT_KEYS or payload['version'] != 1 or payload['kind'] != 'number-order-receipt'
            or not isinstance(payload['order'], str) or not 1 <= len(payload['order']) <= 40
            or not isinstance(payload['node'], str) or not 1 <= len(payload['node']) <= 255
            or not isinstance(payload['digest'], str) or len(payload['digest']) != 64
            or payload['decision'] not in DECISIONS or type(payload['time']) is not int
            # The other server's own words: plain text, short.
            or not isinstance(payload['reason'], str) or len(payload['reason']) > 200 or not payload['reason'].isprintable()):
        raise ValueError('INVALID_REQUEST')
    return payload


def apply_receipt(registry, envelope, private_key, actor, now=None):
    """Record a server's answer and carry it out in the ledger. The same receipt again gives
    the same answer; any other answer to a decided order is refused."""
    payload = _check_receipt(envelope)
    now = int(time.time()) if now is None else now
    if payload['time'] > now + MAX_SKEW:
        raise ValueError('STALE_REQUEST')
    raw = canonical(envelope).decode()
    with registry.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(_key(conn, payload['node']))).verify(
                base64.b64decode(envelope['signature'], validate=True), canonical(payload))
        except (InvalidSignature, ValueError) as error:
            if str(error) == 'NODE_NOT_ENROLLED':
                raise
            raise ValueError('BAD_SIGNATURE') from None
        row = conn.execute('SELECT node, action, payload, expires, state, receipt, result FROM registry_orders WHERE id=?',
                           (payload['order'],)).fetchone()
        if not row or row[0] != payload['node']:
            raise ValueError('ORDER_NOT_FOUND')
        node, action, stored, expires, state, previous, result = row
        order = json.loads(stored)
        if payload['digest'] != digest(order):
            raise ValueError('ORDER_CHANGED')
        if previous is not None:
            if previous != raw:
                raise ValueError('ORDER_CLOSED')
            return {'order': order['id'], 'state': state, **json.loads(result)}
        late_return = action == 'return' and payload['decision'] == 'accept' and state == 'cancelled'
        if not late_return and (state != 'open' or (now >= expires and not (action == 'return' and payload['decision'] == 'accept'))):
            raise ValueError('ORDER_CLOSED')
        note = 'order %s %s by %s' % (order['id'], {'accept': 'accepted', 'refuse': 'refused'}[payload['decision']], node)
        if payload['decision'] == 'refuse':
            state, result = 'refused', {'reason': payload['reason']}
        elif action == 'return':
            # Only what the server still holds unassigned in the ledger: a return made
            # meanwhile through the admin channel is not repeated.
            held = [n for n in order['numbers'] if conn.execute(
                'SELECT 1 FROM registry_numbers WHERE number=? AND node=? AND owner IS NULL', (n, node)).fetchone()]
            state, result = 'accepted', {'returned': held}
            if held:
                result.update(registry._return(conn, node, held, private_key, actor, note, now))
        else:
            batch = 'order-' + order['id'][4:]
            state, result = 'accepted', {'pool': registry._give(conn, node, batch, order['numbers'], private_key, now)}
        conn.execute('UPDATE registry_orders SET state=?, decided=?, receipt=?, result=? WHERE id=?',
                     (state, now, raw, canonical(result).decode(), order['id']))
        registry._audit(conn, now, actor, 'order-' + payload['decision'], {'order': order['id'], 'node': node}, note)
    return {'order': order['id'], 'state': state, **result}
