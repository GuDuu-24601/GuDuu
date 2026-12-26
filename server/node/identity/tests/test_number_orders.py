# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Adjustment orders for self-hosted servers: signed by GuDuu, answered by the server."""
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, select

from guduu_node_identity import number_orders, schema
from guduu_node_identity.number_log import verify
from guduu_node_identity.number_pool import install_pool, pool
from guduu_node_identity.number_policy import reserved_reason
from guduu_node_identity.number_registry import FREEZE_SECONDS, NumberRegistry
from guduu_node_identity.number_service import create_app, signed_request

NOW = 1_800_000_000
DAY = 86400
NODE = 'home.example.com'
FREE = [str(n) for n in range(10000, 10400) if not reserved_reason(str(n))]


@pytest.fixture
def hq(tmp_path):
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    authority = Ed25519PrivateKey.generate()
    node_key = Ed25519PrivateKey.generate()
    public = node_key.public_key().public_bytes_raw().hex()
    clock = {'now': NOW}
    app = create_app(registry, authority.private_bytes_raw(), node_key=lambda n: {public} if n == NODE else set(),
                     clock=lambda: clock['now'])
    client = app.test_client()
    block = client.post('/numbers/v1/blocks', json=signed_request(node_key.private_bytes_raw(), NODE, 'r1', 0, NOW)).json
    return registry, authority, node_key.private_bytes_raw(), client, clock, block


def collect(client, key, now=NOW, node=NODE):
    return client.post('/numbers/v1/orders', json=signed_request(key, node, 'collect', 0, now))


def order(registry, authority, action, numbers, now=NOW, node=NODE):
    return number_orders.create(registry, node, action, numbers, authority.private_bytes_raw(), 'admin-1', 'test order', now=now)


def public_log(registry, authority):
    entries = registry.log(0, 100)['entries']
    return verify(entries, authority.public_key().public_bytes_raw().hex()), entries


def test_a_return_is_collected_answered_and_written_to_the_public_log(hq):
    registry, authority, key, client, clock, block = hq
    numbers = block['pool']['payload']['numbers'][:5]
    signed = order(registry, authority, 'return', numbers)
    got = collect(client, key)
    assert got.status_code == 200 and got.json['orders'] == [signed] and got.json['pools'] == []
    # Collecting changes nothing.
    assert registry.lookup(numbers[0])['state'] == 'held'

    receipt = number_orders.signed_receipt(key, signed['payload'], 'accept', now=NOW + 60)
    clock['now'] = NOW + 60
    answer = client.post('/numbers/v1/receipts', json=receipt)
    assert answer.status_code == 200, answer.json
    assert answer.json['state'] == 'accepted' and answer.json['returned'] == numbers
    assert registry.lookup(numbers[0], now=NOW + 60) == {'number': numbers[0], 'state': 'frozen', 'until': NOW + 60 + FREEZE_SECONDS}
    totals, entries = public_log(registry, authority)
    assert entries[-1]['version'] == 2 and entries[-1]['returned']['payload']['numbers'] == numbers
    assert totals['numbers'] == 15
    # The same receipt again: the same answer. Another answer: refused.
    assert client.post('/numbers/v1/receipts', json=receipt).json == answer.json
    other = number_orders.signed_receipt(key, signed['payload'], 'refuse', now=NOW + 61)
    assert client.post('/numbers/v1/receipts', json=other).json == {'error': 'ORDER_CLOSED'}
    assert collect(client, key, now=NOW + 60).json['orders'] == []
    assert [o['state'] for o in number_orders.listing(registry, NODE, now=NOW + 60)] == ['accepted']


def test_a_gift_is_given_only_when_accepted_and_the_server_installs_it(hq, tmp_path):
    registry, authority, key, client, clock, block = hq
    registry.keep(FREE[:2], 'gift', 'admin-1', 'gift stock', now=NOW)
    signed = order(registry, authority, 'give', FREE[:2])
    # While the order is open nothing else may use these numbers.
    with pytest.raises(ValueError, match='NUMBER_IN_ORDER'):
        registry.unkeep(FREE[:2], 'admin-1', 'x', now=NOW)
    with pytest.raises(ValueError, match='NUMBER_IN_ORDER'):
        registry.give('other.example.com', 'b', FREE[:1], authority.private_bytes_raw(), 'admin-1', 'x', now=NOW)
    with pytest.raises(ValueError, match='NUMBER_IN_ORDER'):
        order(registry, authority, 'give', FREE[1:2])
    assert registry.lookup(FREE[0])['state'] == 'kept'

    answer = client.post('/numbers/v1/receipts', json=number_orders.signed_receipt(key, signed['payload'], 'accept', now=NOW))
    assert answer.status_code == 200, answer.json
    gift = answer.json['pool']
    assert gift['payload']['numbers'] == FREE[:2] and registry.lookup(FREE[0])['node'] == NODE
    assert collect(client, key).json['pools'] == [gift]
    public_log(registry, authority)  # Still a valid log: a gift is an ordinary issue entry.

    engine = create_engine('sqlite:///' + str(tmp_path / 'node.sqlite'))
    schema.metadata.create_all(engine)
    authority_key = authority.public_key().public_bytes_raw()
    install_pool(engine, block['pool'], NODE, authority_key)
    install_pool(engine, gift, NODE, authority_key)
    install_pool(engine, gift, NODE, authority_key)  # Collected twice: installed once.
    with engine.connect() as conn:
        assert set(FREE[:2]) <= set(conn.execute(select(pool.c.number)).scalars())


def test_refused_expired_and_cancelled_orders_leave_numbers_as_they_were(hq):
    registry, authority, key, client, clock, block = hq
    numbers = block['pool']['payload']['numbers']
    refused = order(registry, authority, 'return', numbers[:2])
    answer = client.post('/numbers/v1/receipts', json=number_orders.signed_receipt(
        key, refused['payload'], 'refuse', reason='Still in use by a test account', now=NOW))
    assert answer.json == {'order': refused['payload']['id'], 'state': 'refused', 'reason': 'Still in use by a test account'}
    assert registry.lookup(numbers[0])['state'] == 'held'

    registry.keep(FREE[:1], 'gift', 'admin-1', 'gift stock', now=NOW)
    late = order(registry, authority, 'give', FREE[:1])
    clock['now'] = NOW + 31 * DAY
    assert client.post('/numbers/v1/receipts', json=number_orders.signed_receipt(
        key, late['payload'], 'accept', now=NOW + 31 * DAY)).json == {'error': 'ORDER_CLOSED'}
    assert registry.lookup(FREE[0], now=NOW + 31 * DAY)['state'] == 'kept'
    assert collect(client, key, now=NOW + 31 * DAY).json['orders'] == []
    registry.unkeep(FREE[:1], 'admin-1', 'back to circulation', now=NOW + 31 * DAY)  # Free again once expired.

    clock['now'] = NOW
    registry.keep(FREE[2:3], 'gift', 'admin-1', 'gift stock', now=NOW)
    cancelled_gift = order(registry, authority, 'give', FREE[2:3])
    number_orders.cancel(registry, cancelled_gift['payload']['id'], 'admin-1', 'changed my mind', now=NOW)
    assert client.post('/numbers/v1/receipts', json=number_orders.signed_receipt(
        key, cancelled_gift['payload'], 'accept', now=NOW)).json == {'error': 'ORDER_CLOSED'}
    # A server that already applied a return offline can still report it after a cancel.
    offline = order(registry, authority, 'return', numbers[2:4])
    number_orders.cancel(registry, offline['payload']['id'], 'admin-1', 'no answer', now=NOW)
    answer = client.post('/numbers/v1/receipts', json=number_orders.signed_receipt(key, offline['payload'], 'accept', now=NOW))
    assert answer.json['state'] == 'accepted' and answer.json['returned'] == numbers[2:4]
    states = {o['id']: o['state'] for o in number_orders.listing(registry, NODE, now=NOW + 31 * DAY)}
    assert states == {refused['payload']['id']: 'refused', late['payload']['id']: 'expired',
                      cancelled_gift['payload']['id']: 'cancelled', offline['payload']['id']: 'accepted'}


def test_only_the_enrolled_server_can_collect_or_answer(hq):
    registry, authority, key, client, clock, block = hq
    numbers = block['pool']['payload']['numbers']
    signed = order(registry, authority, 'return', numbers[:1])
    stranger = Ed25519PrivateKey.generate().private_bytes_raw()
    assert collect(client, stranger).json == {'error': 'KEY_CHANGED'}
    assert collect(client, stranger, node='other.example.com').json == {'error': 'NODE_NOT_ENROLLED'}
    assert collect(client, key, now=NOW - 3600).json == {'error': 'STALE_REQUEST'}
    forged = number_orders.signed_receipt(stranger, signed['payload'], 'accept', now=NOW)
    assert client.post('/numbers/v1/receipts', json=forged).json == {'error': 'BAD_SIGNATURE'}
    changed = number_orders.signed_receipt(key, {**signed['payload'], 'numbers': numbers[:2]}, 'accept', now=NOW)
    assert client.post('/numbers/v1/receipts', json=changed).json == {'error': 'ORDER_CHANGED'}
    future = number_orders.signed_receipt(key, signed['payload'], 'accept', now=NOW + 3600)
    assert client.post('/numbers/v1/receipts', json=future).json == {'error': 'STALE_REQUEST'}
    odd = number_orders.signed_receipt(key, signed['payload'], 'refuse', reason='bad\nline', now=NOW)
    assert client.post('/numbers/v1/receipts', json=odd).json == {'error': 'INVALID_REQUEST'}
    assert registry.lookup(numbers[0])['state'] == 'held'


def test_orders_name_only_what_can_be_done(hq):
    registry, authority, key, client, clock, block = hq
    numbers = block['pool']['payload']['numbers']
    with pytest.raises(ValueError, match='NODE_NOT_ENROLLED'):
        order(registry, authority, 'return', numbers[:1], node='app.example.com')
    with pytest.raises(ValueError, match='NUMBER_NOT_HELD_BY_NODE'):
        order(registry, authority, 'return', FREE[:1])
    with pytest.raises(ValueError, match='NUMBER_NOT_KEPT'):
        order(registry, authority, 'give', FREE[:1])
    with pytest.raises(ValueError, match='NUMBER_ALREADY_GIVEN'):
        order(registry, authority, 'give', numbers[:1])
    with pytest.raises(ValueError, match='INVALID_ACTION'):
        order(registry, authority, 'rebind', numbers[:1])
    with pytest.raises(ValueError, match='REASON_REQUIRED'):
        number_orders.create(registry, NODE, 'return', numbers[:1], authority.private_bytes_raw(), 'admin-1', ' ', now=NOW)
    order(registry, authority, 'return', numbers[:1])
    with pytest.raises(ValueError, match='NUMBER_IN_ORDER'):
        registry.return_numbers(NODE, numbers[:1], authority.private_bytes_raw(), 'admin-1', 'x', now=NOW)
    assert [r['action'] for r in registry.audit()] == ['order']
