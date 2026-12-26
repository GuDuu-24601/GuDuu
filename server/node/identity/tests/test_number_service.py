# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import socket

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine

from guduu_node_identity import schema
from guduu_node_identity.number_pool import install_pool
from guduu_node_identity.number_policy import reserved_reason
from guduu_node_identity.number_registry import NumberRegistry
from guduu_node_identity.number_service import check_request, create_app, fetch_node_key, signed_request, valid_node

NOW = 1_800_000_000


@pytest.fixture
def service(tmp_path):
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    authority = Ed25519PrivateKey.generate().private_bytes_raw()
    nodes = {}
    clock = {'now': NOW}
    app = create_app(registry, authority, node_key=lambda node: {nodes[node]} if node in nodes else set(), clock=lambda: clock['now'])
    return app.test_client(), registry, authority, nodes, clock


def node(nodes, name='home.example.com'):
    key = Ed25519PrivateKey.generate().private_bytes_raw()
    nodes[name] = Ed25519PrivateKey.from_private_bytes(key).public_key().public_bytes_raw().hex()
    return key


def ask(client, key, name='home.example.com', used=0, request='r1', now=NOW):
    return client.post('/numbers/v1/blocks', json=signed_request(key, name, request, used, now))


def test_blocks_start_small_double_and_install_on_the_node(service):
    client, registry, authority, nodes, clock = service
    key = node(nodes)
    first = ask(client, key)
    assert first.status_code == 200, first.json
    pool = first.json['pool']
    numbers = pool['payload']['numbers']
    assert len(numbers) == 20 and all(len(n) == 5 and not reserved_reason(n) for n in numbers)
    assert first.headers['Cache-Control'] == 'no-store'
    # The same request returns the same block; the next one waits until 80% is used.
    assert ask(client, key).json['pool'] == pool
    assert ask(client, key, used=15, request='r2').json == {'error': 'NOT_YET_NEEDED'}
    assert ask(client, key, used=21, request='r2').json == {'error': 'INVALID_REQUEST'}
    second = ask(client, key, used=16, request='r2').json['pool']['payload']['numbers']
    assert len(second) == 40 and not set(second) & set(numbers)
    third = ask(client, key, used=48, request='r3').json['pool']['payload']['numbers']
    assert len(third) == 80
    assert ask(client, key, used=112, request='r4').json == {'error': 'DAILY_LIMIT'}
    clock['now'] += 86401
    assert len(ask(client, key, used=112, request='r4', now=clock['now']).json['pool']['payload']['numbers']) == 160
    # The node installs the block with the authority key the service publishes.
    engine = create_engine('sqlite://')
    schema.install_schema(engine)
    public = Ed25519PrivateKey.from_private_bytes(authority).public_key().public_bytes_raw()
    assert client.get('/numbers/v1/authority').json == {'key': public.hex()}
    install_pool(engine, pool, 'home.example.com', public)


def test_a_node_whose_numbers_were_all_taken_back_gets_new_ones(service):
    client, registry, authority, nodes, clock = service
    key = node(nodes)
    first = ask(client, key, request='held-0-b0').json['pool']['payload']['numbers']
    registry.return_numbers('home.example.com', first, authority, 'admin-1', 'order', now=NOW)
    # Asking again with the same id would only repeat the block it returned.
    again = ask(client, key, request='held-0-b1').json['pool']['payload']['numbers']
    assert len(again) == 40 and not set(again) & set(first)


def test_blocks_are_capped_at_a_thousand(service):
    client, registry, authority, nodes, clock = service
    key = node(nodes)
    held = used = 0
    sizes = []
    for i in range(8):
        clock['now'] = NOW + i * 86401
        block = ask(client, key, used=used, request=f'r{i}', now=clock['now']).json['pool']['payload']['numbers']
        sizes.append(len(block))
        held += len(block)
        used = held
    assert sizes == [20, 40, 80, 160, 320, 640, 1000, 1000]


def test_requests_must_be_signed_fresh_and_from_the_named_node(service):
    client, registry, authority, nodes, clock = service
    key = node(nodes)
    other = Ed25519PrivateKey.generate().private_bytes_raw()
    assert ask(client, other).json == {'error': 'NODE_KEY_UNVERIFIED'}
    assert ask(client, key, name='unknown.example.com').json == {'error': 'NODE_KEY_UNVERIFIED'}
    assert ask(client, key, now=NOW - 301).json == {'error': 'STALE_REQUEST'}
    forged = signed_request(key, 'home.example.com', 'r1', 0, NOW)
    forged['payload']['used'] = 5
    assert client.post('/numbers/v1/blocks', json=forged).json == {'error': 'BAD_SIGNATURE'}
    assert client.post('/numbers/v1/blocks', data='nope').json == {'error': 'INVALID_REQUEST'}
    for name in ['10.0.0.1', 'localhost', 'home.example.com:8443', 'Home.Example.com', 'a..b.com']:
        assert not valid_node(name), name
    with pytest.raises(ValueError, match='INVALID_REQUEST'):
        check_request({'payload': {**forged['payload'], 'extra': 1}, 'signature': forged['signature']}, NOW)
    # A node that changes its key keeps its numbers but cannot take more with the new key.
    assert ask(client, key).status_code == 200
    nodes['home.example.com'] = Ed25519PrivateKey.from_private_bytes(other).public_key().public_bytes_raw().hex()
    assert ask(client, other, used=16, request='r2').json == {'error': 'KEY_CHANGED'}


def test_new_nodes_a_day_are_limited(service, monkeypatch):
    client, registry, authority, nodes, clock = service
    monkeypatch.setattr('guduu_node_identity.number_registry.NEW_NODES_PER_DAY', 2)
    keys = [node(nodes, f'n{i}.example.com') for i in range(3)]
    assert [ask(client, k, name=f'n{i}.example.com').status_code for i, k in enumerate(keys)] == [200, 200, 429]


def test_sequential_numbers_are_kept_back():
    for number in ['12345', '98765', '345678', '19876543', '345671']:
        assert reserved_reason(number) == 'sequential', number
    for number in ['12346', '13579', '1234', '120345']:
        assert reserved_reason(number) != 'sequential', number


def test_node_key_is_only_fetched_from_public_addresses(monkeypatch):
    def unknown(*a, **k): raise socket.gaierror('no such name')
    monkeypatch.setattr('socket.getaddrinfo', unknown)
    with pytest.raises(ValueError, match='NODE_KEY_UNVERIFIED'):
        fetch_node_key('missing.example.com')
    monkeypatch.setattr('socket.getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('10.1.2.3', 443))])
    with pytest.raises(ValueError, match='NODE_KEY_UNVERIFIED'):
        fetch_node_key('home.example.com')
    monkeypatch.setattr('socket.getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('8.8.8.8', 443)), (2, 1, 6, '', ('127.0.0.1', 443))])
    with pytest.raises(ValueError, match='NODE_KEY_UNVERIFIED'):
        fetch_node_key('home.example.com')


def test_block_requests_name_themselves():
    """Cloudflare in front of numbers.guduu.co refuses Python's default User-Agent."""
    import io
    from unittest.mock import patch
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from guduu_node_identity import number_service
    seen = []

    class Reply(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *exc): return False

    def urlopen(request, timeout):
        seen.append(request)
        return Reply(b'{"payload": {}, "signature": ""}')

    with patch('urllib.request.urlopen', urlopen):
        number_service.request_block('https://numbers.example.com', Ed25519PrivateKey.generate().private_bytes_raw(),
                                     'home.example.com', 0, 'held-0')
    assert seen[0].full_url == 'https://numbers.example.com/numbers/v1/blocks'
    assert seen[0].get_header('User-agent') == 'GuDuu-numbers'
