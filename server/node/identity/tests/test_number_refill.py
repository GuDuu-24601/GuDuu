# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import stat

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, insert, select

from guduu_node_identity import number_service, people, schema
from guduu_node_identity.number_refill import counts, create_node_key, refill, retry_delay, write_status
from guduu_node_identity.number_registry import NumberRegistry
from guduu_node_identity.number_service import create_app, signed_request

NODE = 'home.example.com'


@pytest.fixture
def setup(tmp_path):
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    authority = Ed25519PrivateKey.generate().private_bytes_raw()
    public = Ed25519PrivateKey.from_private_bytes(authority).public_key().public_bytes_raw().hex()
    node_public = create_node_key(tmp_path / 'node.key')
    clock = {'now': 1_800_000_000}
    app = create_app(registry, authority, node_key=lambda name: {node_public} if name == NODE else set(),
                     clock=lambda: clock['now'])
    client = app.test_client()
    asked = []

    def ask(service, private_key, node, used, request_id):
        asked.append((used, request_id))
        response = client.post('/numbers/v1/blocks', json=signed_request(private_key, node, request_id, used, clock['now']))
        if response.status_code != 200:
            raise ValueError(response.get_json()['error'])
        return response.get_json()

    engine = create_engine('sqlite://')
    schema.install_schema(engine)
    config = {'service': 'https://numbers.example.com', 'authority': public, 'node': NODE,
              'node_key_path': str(tmp_path / 'node.key')}
    return engine, config, ask, asked, clock


def add_account(engine, address, name=''):
    with engine.begin() as conn:
        conn.execute(insert(schema.account).values(address=address, kind='person', custody='node', issuer=NODE,
                                                   display_name=name, status='active', created_at=1))
        people.ensure_person(conn, address, name)


def test_node_key_is_owner_only(tmp_path):
    public = create_node_key(tmp_path / 'k')
    assert len(public) == 64 and stat.S_IMODE(os.stat(tmp_path / 'k').st_mode) == 0o600
    with pytest.raises(FileExistsError):
        create_node_key(tmp_path / 'k')


def test_first_block_numbers_accounts_made_before_it_and_refills_at_80_percent(setup):
    engine, config, ask, asked, clock = setup
    # Accounts made while no block was installed keep working without a number.
    add_account(engine, 'guduu1early', '')
    status = refill(engine, config, ask, now=lambda: clock['now'])
    assert status['error'] is None and (status['held'], status['used']) == (20, 1)
    with engine.connect() as conn:
        early = conn.execute(select(people.people).where(people.people.c.address == 'guduu1early')).mappings().one()
        name = conn.execute(select(schema.account.c.display_name).where(schema.account.c.address == 'guduu1early')).scalar_one()
    assert len(early['number']) == 5 and name == early['number']
    for i in range(14):
        add_account(engine, 'guduu1user%02d' % i, 'User %d' % i)
    # 15 of 20 used: not yet.
    assert refill(engine, config, ask)['held'] == 20 and len(asked) == 1
    add_account(engine, 'guduu1user14', '')
    status = refill(engine, config, ask)
    assert (status['held'], status['used'], status['error']) == (60, 16, None)
    assert asked == [(0, 'held-0-b0'), (16, 'held-20-b1')]


def test_a_retried_request_installs_the_same_block_once(setup):
    engine, config, ask, asked, clock = setup
    first = ask(config['service'], open(config['node_key_path'], 'rb').read(), NODE, 0, 'held-0-b0')
    again = refill(engine, config, lambda *a, **k: first)
    assert again['held'] == 20
    assert refill(engine, config, lambda *a, **k: first)['held'] == 20


def test_refuses_blocks_not_signed_by_the_pinned_authority(setup):
    engine, config, ask, asked, clock = setup
    other = dict(config, authority='00' * 32)
    assert refill(engine, other, ask)['error'] == 'AUTHORITY_MISMATCH'
    got = ask(config['service'], open(config['node_key_path'], 'rb').read(), NODE, 0, 'held-0-b0')
    forged = json.loads(json.dumps(got))
    forged['pool']['payload']['numbers'][0] = '99998'
    assert refill(engine, config, lambda *a, **k: forged)['error'] == 'INVALID_POOL'
    assert counts(engine) == (0, 0)


def test_unreachable_or_refusing_service_is_reported_not_raised(setup):
    engine, config, ask, asked, clock = setup
    def down(*a, **k): raise OSError('no route')
    assert refill(engine, config, down)['error'] == 'SERVICE_UNREACHABLE'
    def refused(*a, **k): raise ValueError('NODE_KEY_UNVERIFIED')
    assert refill(engine, config, refused)['error'] == 'NODE_KEY_UNVERIFIED'
    with pytest.raises(ValueError):
        refill(engine, dict(config, node='10.0.0.1'), ask)


def test_status_file_holds_only_counts(tmp_path, setup):
    engine, config, ask, asked, clock = setup
    write_status(tmp_path / 's.json', refill(engine, config, ask))
    assert set(json.loads((tmp_path / 's.json').read_text())) == {'held', 'used', 'checked_at', 'error'}


def test_txt_record_proves_the_key_only_when_both_resolvers_agree(monkeypatch):
    key = 'ab' * 32
    answers = {}

    class Response:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n): return self.body

    def urlopen(call, timeout):
        resolver = call.full_url.split('?')[0]
        assert '_guduu-number-key.home.example.com' in call.full_url
        return Response(json.dumps({'Answer': [{'type': 16, 'data': answers[resolver]}]}).encode())

    monkeypatch.setattr('urllib.request.urlopen', urlopen)
    a, b = number_service.RESOLVERS
    answers.update({a: '"guduu-number-key=%s"' % key, b: '"guduu-number-key=%s"' % key})
    assert number_service.txt_keys('home.example.com') == {key}
    answers[b] = '"guduu-number-key=%s"' % ('cd' * 32)
    assert number_service.txt_keys('home.example.com') == set()
    answers[b] = '"something else"'
    assert number_service.txt_keys('home.example.com') == set()

    def failing(node, timeout=5): raise ValueError('NODE_KEY_UNVERIFIED')
    monkeypatch.setattr(number_service, 'fetch_node_key', failing)
    answers[b] = answers[a]
    assert number_service.node_keys('home.example.com') == {key}


def test_retries_start_after_a_minute_and_back_off_to_fifteen():
    assert [retry_delay(n) for n in (1, 2, 3, 4, 5, 6, 20)] == [60, 120, 240, 480, 900, 900, 900]
