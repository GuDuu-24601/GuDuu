# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Self-hosted server: GuDuu's number adjustment orders, kept for this server's administrator.

The numbers service collects orders signed by GuDuu's number authority for this server
(see number_orders on GuDuu's side) and stores them here. Collecting never changes a
number: the administrator lists the orders and accepts or refuses each one,

    docker compose -f DIR/compose.json exec -T numbers python -m guduu_node_identity.number_inbox list
    docker compose -f DIR/compose.json exec -T numbers python -m guduu_node_identity.number_inbox accept ORDER
    docker compose -f DIR/compose.json exec -T numbers python -m guduu_node_identity.number_inbox refuse ORDER --reason "..."

and the answer is signed with this server's own number key and sent back within a
minute. Accepting a return removes those numbers from this server's pool, in one
transaction and only if none of them was given to an account. Accepting a gift adds the
numbers once GuDuu sends the signed batch. A server without internet imports an order
file (import, from standard input) and hands back the receipt it prints (receipt).
"""
import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import BigInteger, Column, MetaData, String, Table, Text, delete, insert, select, update

from . import number_pool
from .number_orders import ACTIONS, signed_receipt
from .number_policy import POLICY
from .number_registry import canonical

metadata = MetaData()
inbox = Table('identity_number_orders', metadata,
    Column('id', String(40), primary_key=True), Column('order', Text, nullable=False),
    Column('received', BigInteger, nullable=False), Column('state', String(16), nullable=False),
    Column('decided', BigInteger), Column('receipt', Text), Column('answer', Text))
ORDER_KEYS = {'version', 'kind', 'id', 'node', 'action', 'numbers', 'issued', 'expires', 'policy'}
# waiting: nobody answered yet. accepted/refused: answered here, receipt not yet confirmed
# by GuDuu. sent: GuDuu recorded the receipt. closed: GuDuu no longer takes an answer.
STATES = ('waiting', 'accepted', 'refused', 'sent', 'closed')


def check_order(envelope, node, authority):
    """A signed order for this server from the pinned authority, or ValueError."""
    if (not isinstance(envelope, dict) or set(envelope) != {'payload', 'signature'} or not isinstance(envelope['payload'], dict)
            or not isinstance(envelope['signature'], str)):
        raise ValueError('INVALID_ORDER')
    order = envelope['payload']
    try:
        Ed25519PublicKey.from_public_bytes(authority).verify(base64.b64decode(envelope['signature'], validate=True), canonical(order))
    except (InvalidSignature, ValueError):
        raise ValueError('INVALID_ORDER') from None
    if (set(order) != ORDER_KEYS or order['version'] != 1 or order['kind'] != 'number-order' or order['policy'] != POLICY
            or order['action'] not in ACTIONS or not isinstance(order['id'], str) or not 1 <= len(order['id']) <= 40
            or not isinstance(order['numbers'], list) or not 1 <= len(order['numbers']) <= ACTIONS[order['action']]
            or not all(isinstance(n, str) for n in order['numbers'])
            or type(order['issued']) is not int or type(order['expires']) is not int):
        raise ValueError('INVALID_ORDER')
    if order['node'] != node:
        raise ValueError('ORDER_FOR_ANOTHER_SERVER')
    return order


def store(engine, envelope, node, authority, now=None):
    """Keep one order for the administrator; the same order again changes nothing."""
    order = check_order(envelope, node, authority)
    now = int(time.time()) if now is None else now
    metadata.create_all(engine)
    with engine.begin() as conn:
        old = conn.execute(select(inbox.c.order).where(inbox.c.id == order['id'])).scalar_one_or_none()
        if old is not None:
            if json.loads(old) != order:
                raise ValueError('ORDER_CHANGED')
            return False
        conn.execute(insert(inbox).values(id=order['id'], order=canonical(order).decode(), received=now, state='waiting'))
    return True


def listing(engine, now=None):
    now = int(time.time()) if now is None else now
    metadata.create_all(engine)
    with engine.connect() as conn:
        rows = conn.execute(select(inbox).order_by(inbox.c.received, inbox.c.id)).mappings().all()
    out = []
    for row in rows:
        order = json.loads(row['order'])
        state = 'expired' if row['state'] == 'waiting' and order['expires'] <= now else row['state']
        out.append({'id': row['id'], 'action': order['action'], 'numbers': order['numbers'], 'expires': order['expires'],
                    'state': state, 'decided': row['decided'], 'answer': json.loads(row['answer']) if row['answer'] else None})
    return out


def waiting(engine, now=None):
    return sum(1 for row in listing(engine, now) if row['state'] == 'waiting')


def unsent(engine):
    """How many answers wait to be sent to GuDuu."""
    with engine.connect() as conn:
        return len(conn.execute(select(inbox.c.id).where(inbox.c.state.in_(('accepted', 'refused')))).all())


def decide(engine, node_key, ident, decision, reason='', now=None):
    """The administrator's answer; returns the signed receipt (also for handing over by hand)."""
    if decision not in ('accept', 'refuse'):
        raise ValueError('INVALID_DECISION')
    if not isinstance(reason, str) or len(reason) > 200 or not reason.isprintable():
        raise ValueError('INVALID_REASON')
    now = int(time.time()) if now is None else now
    metadata.create_all(engine)
    with engine.begin() as conn:
        row = conn.execute(select(inbox).where(inbox.c.id == ident).with_for_update()).mappings().first()
        if not row:
            raise ValueError('ORDER_NOT_FOUND')
        if row['state'] != 'waiting':
            raise ValueError('ORDER_ALREADY_ANSWERED')
        order = json.loads(row['order'])
        if order['expires'] <= now:
            raise ValueError('ORDER_EXPIRED')
        if decision == 'accept' and order['action'] == 'return':
            # All or nothing: a number given to an account in the meantime stops the whole return.
            removed = conn.execute(delete(number_pool.pool).where(number_pool.pool.c.number.in_(order['numbers']),
                                                                  number_pool.pool.c.owner.is_(None))).rowcount
            if removed != len(order['numbers']):
                raise ValueError('NUMBER_IN_USE')
        receipt = signed_receipt(node_key, order, decision, reason, now)
        conn.execute(update(inbox).where(inbox.c.id == ident).values(
            state={'accept': 'accepted', 'refuse': 'refused'}[decision], decided=now, receipt=json.dumps(receipt)))
    return receipt


def receipt(engine, ident):
    with engine.connect() as conn:
        value = conn.execute(select(inbox.c.receipt).where(inbox.c.id == ident)).scalar_one_or_none()
    if value is None:
        raise ValueError('NO_RECEIPT')
    return json.loads(value)


def sync(engine, config, ask, send, now=None):
    """One exchange with GuDuu: keep new orders, install accepted gifts, send answers.
    Returns how many orders wait for the administrator. Nothing is decided here."""
    node, authority = config['node'], bytes.fromhex(config['authority'])
    metadata.create_all(engine)
    got = ask(config['service'], Path(config['node_key_path']).read_bytes(), node, now)
    if not isinstance(got, dict) or got.get('authority') != config['authority']:
        raise ValueError('AUTHORITY_MISMATCH')
    for envelope in got.get('orders') or []:
        try:
            store(engine, envelope, node, authority, now)
        except ValueError:
            continue  # Not ours or not signed: never stored.
    for pool in got.get('pools') or []:
        number_pool.install_pool(engine, pool, node, authority)
    with engine.connect() as conn:
        answered = conn.execute(select(inbox.c.id, inbox.c.receipt).where(inbox.c.state.in_(('accepted', 'refused')))).all()
    for ident, value in answered:
        try:
            result = send(config['service'], json.loads(value))
            state, answer = 'sent', result
        except ValueError as error:
            if str(error) not in ('ORDER_CLOSED', 'ORDER_NOT_FOUND', 'ORDER_CHANGED'):
                continue  # Try again on the next check.
            state, answer = 'closed', {'error': str(error)}
        with engine.begin() as conn:
            conn.execute(update(inbox).where(inbox.c.id == ident).values(state=state, answer=json.dumps(answer)))
        if state == 'sent' and isinstance(answer.get('pool'), dict):
            number_pool.install_pool(engine, answer['pool'], node, authority)
    return waiting(engine, now)


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="GuDuu's number adjustment orders for this server")
    parser.add_argument('action', choices=['list', 'show', 'accept', 'refuse', 'import', 'receipt'])
    parser.add_argument('order', nargs='?')
    parser.add_argument('--config', default=os.environ.get('GUDUU_NUMBERS_CONFIG', '/state/numbers.json'))
    parser.add_argument('--reason', default='')
    parser.add_argument('--input', help='import: an order file handed over by GuDuu (default: read it from standard input)')
    parser.add_argument('--output', help='receipt: where to write the receipt to hand back (default: print it)')
    args = parser.parse_args(argv)
    config = json.loads(Path(args.config).read_text())
    from .serve import engine_from_config
    engine = engine_from_config({'database_url_path': config['database_url_path']})
    try:
        if args.action == 'list':
            print(json.dumps(listing(engine), indent=2))
        elif args.action == 'show':
            row = next((r for r in listing(engine) if r['id'] == args.order), None)
            if row is None:
                raise ValueError('ORDER_NOT_FOUND')
            print(json.dumps(row, indent=2))
        elif args.action == 'import':
            # The command runs inside the container, so a file on the host comes in on standard input.
            text = sys.stdin.read() if args.input in (None, '-') else Path(args.input).read_text()
            store(engine, json.loads(text), config['node'], bytes.fromhex(config['authority']))
            print('Stored. Review it with: list')
        elif args.action in ('accept', 'refuse'):
            if not args.order:
                raise ValueError('ORDER_REQUIRED')
            decide(engine, Path(config['node_key_path']).read_bytes(), args.order, args.action, args.reason)
            print('Answered. It is sent to GuDuu within a minute. A server without internet prints it for GuDuu instead: number_inbox receipt %s > receipt.json' % args.order)
        else:
            value = json.dumps(receipt(engine, args.order), indent=2)
            if args.output:
                Path(args.output).write_text(value + '\n')
            else:
                print(value)
    except ValueError as error:
        print('Refused:', error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
