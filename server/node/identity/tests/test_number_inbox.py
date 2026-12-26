# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A self-hosted server's side of GuDuu's number adjustment orders, end to end with the HQ service."""
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, select, update

from guduu_node_identity import number_inbox, number_orders, number_refill, schema
from guduu_node_identity.number_log import verify
from guduu_node_identity.number_pool import install_pool, pool
from guduu_node_identity.number_policy import reserved_reason
from guduu_node_identity.number_registry import NumberRegistry
from guduu_node_identity.number_service import create_app, signed_request

NOW = 1_800_000_000
DAY = 86400
NODE = 'home.example.com'
FREE = [str(n) for n in range(10000, 10400) if not reserved_reason(str(n))]


@pytest.fixture
def setup(tmp_path):
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    authority = Ed25519PrivateKey.generate()
    node_key = Ed25519PrivateKey.generate()
    public = node_key.public_key().public_bytes_raw().hex()
    clock = {'now': NOW}
    client = create_app(registry, authority.private_bytes_raw(), node_key=lambda n: {public} if n == NODE else set(),
                        clock=lambda: clock['now']).test_client()
    block = client.post('/numbers/v1/blocks', json=signed_request(node_key.private_bytes_raw(), NODE, 'r1', 0, NOW)).json['pool']
    engine = create_engine('sqlite:///' + str(tmp_path / 'node.sqlite'))
    schema.metadata.create_all(engine)
    authority_hex = authority.public_key().public_bytes_raw().hex()
    install_pool(engine, block, NODE, bytes.fromhex(authority_hex))
    key_path = tmp_path / 'number_node.key'
    key_path.write_bytes(node_key.private_bytes_raw())
    config = {'service': 'https://numbers.example', 'authority': authority_hex, 'node': NODE, 'node_key_path': str(key_path)}

    def ask(service, key, node, now):
        answer = client.post('/numbers/v1/orders', json=signed_request(key, node, 'collect', 0, clock['now']))
        if 'error' in answer.json:
            raise ValueError(answer.json['error'])
        return answer.json

    def send(service, receipt):
        answer = client.post('/numbers/v1/receipts', json=receipt)
        if 'error' in answer.json:
            raise ValueError(answer.json['error'])
        return answer.json

    class Setup:
        pass
    s = Setup()
    s.__dict__.update(registry=registry, authority=authority, engine=engine, config=config, block=block, clock=clock,
                      node_key=node_key.private_bytes_raw(), sync=lambda: number_inbox.sync(engine, config, ask, send, clock['now']),
                      ask=ask, send=send)
    return s


def order(s, action, numbers):
    return number_orders.create(s.registry, NODE, action, numbers, s.authority.private_bytes_raw(), 'admin-1', 'test', now=NOW)


def held(s):
    with s.engine.connect() as conn:
        return set(conn.execute(select(pool.c.number)).scalars())


def test_a_return_waits_for_the_administrator_then_reaches_the_public_log(setup):
    s = setup
    numbers = s.block['payload']['numbers'][:4]
    signed = order(s, 'return', numbers)
    assert s.sync() == 1
    assert s.sync() == 1  # Collected again: stored once.
    assert set(numbers) <= held(s)  # Collecting carries nothing out.
    assert [(o['id'], o['state']) for o in number_inbox.listing(s.engine, NOW)] == [(signed['payload']['id'], 'waiting')]

    assert number_inbox.unsent(s.engine) == 0
    number_inbox.decide(s.engine, s.node_key, signed['payload']['id'], 'accept', now=NOW)
    assert number_inbox.unsent(s.engine) == 1  # The refill loop sends it on its next minute.
    assert not set(numbers) & held(s)
    with pytest.raises(ValueError, match='ORDER_ALREADY_ANSWERED'):
        number_inbox.decide(s.engine, s.node_key, signed['payload']['id'], 'refuse', now=NOW)
    assert s.registry.lookup(numbers[0])['state'] == 'held'  # GuDuu only knows once the receipt arrives.
    assert s.sync() == 0
    assert s.registry.lookup(numbers[0], now=NOW)['state'] == 'frozen'
    assert number_inbox.unsent(s.engine) == 0
    assert number_inbox.listing(s.engine, NOW)[0]['state'] == 'sent'
    entries = s.registry.log(0, 100)['entries']
    assert verify(entries, s.config['authority'])['numbers'] == 16


def test_a_number_given_to_an_account_stops_the_whole_return(setup):
    s = setup
    numbers = s.block['payload']['numbers'][:3]
    signed = order(s, 'return', numbers)
    s.sync()
    with s.engine.begin() as conn:
        conn.execute(update(pool).where(pool.c.number == numbers[1]).values(owner='a' * 44))
    with pytest.raises(ValueError, match='NUMBER_IN_USE'):
        number_inbox.decide(s.engine, s.node_key, signed['payload']['id'], 'accept', now=NOW)
    assert set(numbers) <= held(s)
    number_inbox.decide(s.engine, s.node_key, signed['payload']['id'], 'refuse', reason='One is in use', now=NOW)
    s.sync()
    assert number_orders.listing(s.registry, NODE, now=NOW)[0]['state'] == 'refused'
    assert set(numbers) <= held(s) and s.registry.lookup(numbers[0])['state'] == 'held'


def test_an_accepted_gift_arrives_as_a_signed_batch(setup):
    s = setup
    s.registry.keep(FREE[:2], 'gift', 'admin-1', 'gift stock', now=NOW)
    signed = order(s, 'give', FREE[:2])
    s.sync()
    assert not set(FREE[:2]) & held(s)
    number_inbox.decide(s.engine, s.node_key, signed['payload']['id'], 'accept', now=NOW)
    s.sync()
    assert set(FREE[:2]) <= held(s)
    s.sync()  # The gift is offered again for a while; installing it twice changes nothing.
    assert len([n for n in held(s) if n in FREE[:2]]) == 2


def test_a_server_without_internet_imports_the_order_and_hands_back_the_receipt(setup, tmp_path):
    s = setup
    numbers = s.block['payload']['numbers'][:2]
    signed = order(s, 'return', numbers)
    file = tmp_path / 'order.json'
    file.write_text(json.dumps(signed))
    number_inbox.store(s.engine, json.loads(file.read_text()), NODE, bytes.fromhex(s.config['authority']), now=NOW)
    number_inbox.decide(s.engine, s.node_key, signed['payload']['id'], 'accept', now=NOW)
    handed = number_inbox.receipt(s.engine, signed['payload']['id'])
    done = number_orders.apply_receipt(s.registry, handed, s.authority.private_bytes_raw(), 'admin-1', now=NOW)
    assert done['state'] == 'accepted' and done['returned'] == numbers


def test_the_offline_commands_read_the_order_and_print_the_receipt(setup, tmp_path, monkeypatch, capsys):
    # The commands run inside the container, so the order comes in on standard input and
    # the receipt goes out on standard output.
    import io
    from guduu_node_identity import serve
    s = setup
    signed = order(s, 'return', s.block['payload']['numbers'][:1])
    path = tmp_path / 'numbers.json'
    path.write_text(json.dumps({**s.config, 'database_url_path': 'unused'}))
    monkeypatch.setattr(serve, 'engine_from_config', lambda config: s.engine)
    monkeypatch.setattr('sys.stdin', io.StringIO(json.dumps(signed)))
    assert number_inbox.main(['import', '--config', str(path)]) == 0
    assert number_inbox.main(['accept', signed['payload']['id'], '--config', str(path)]) == 0
    capsys.readouterr()
    assert number_inbox.main(['receipt', signed['payload']['id'], '--config', str(path)]) == 0
    handed = json.loads(capsys.readouterr().out)
    assert number_orders.apply_receipt(s.registry, handed, s.authority.private_bytes_raw(), 'admin-1', now=NOW)['state'] == 'accepted'


def test_orders_not_signed_by_the_pinned_authority_or_for_another_server_are_never_stored(setup):
    s = setup
    numbers = s.block['payload']['numbers'][:1]
    signed = order(s, 'return', numbers)
    authority = bytes.fromhex(s.config['authority'])
    stranger = Ed25519PrivateKey.generate()
    forged = {'payload': signed['payload'], 'signature': number_orders.signed_receipt(
        stranger.private_bytes_raw(), signed['payload'], 'accept')['signature']}
    with pytest.raises(ValueError, match='INVALID_ORDER'):
        number_inbox.store(s.engine, forged, NODE, authority)
    with pytest.raises(ValueError, match='ORDER_FOR_ANOTHER_SERVER'):
        number_inbox.store(s.engine, signed, 'other.example.com', authority)
    with pytest.raises(ValueError, match='AUTHORITY_MISMATCH'):
        number_inbox.sync(s.engine, {**s.config, 'authority': stranger.public_key().public_bytes_raw().hex()}, s.ask, s.send, NOW)
    assert number_inbox.listing(s.engine, NOW) == []


def test_expired_orders_cannot_be_answered_and_a_failure_never_stops_the_supply(setup):
    s = setup
    signed = order(s, 'return', s.block['payload']['numbers'][:1])
    s.sync()
    with pytest.raises(ValueError, match='ORDER_EXPIRED'):
        number_inbox.decide(s.engine, s.node_key, signed['payload']['id'], 'accept', now=NOW + 31 * DAY)
    assert number_inbox.listing(s.engine, NOW + 31 * DAY)[0]['state'] == 'expired'

    def down(*args):
        raise OSError('unreachable')
    status = number_refill.orders(s.engine, s.config, {}, ask=down, send=s.send, now=lambda: NOW)
    assert status == {'orders_error': 'SERVICE_UNREACHABLE'}
    status = number_refill.orders(s.engine, s.config, {}, ask=s.ask, send=s.send, now=lambda: NOW)
    assert status == {'orders_waiting': 1, 'orders_error': None}
