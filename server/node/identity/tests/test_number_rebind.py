# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Core and gift numbers: kept in the HQ ledger, given to one node, then moved onto an account."""
import sqlite3

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, insert, select

from guduu_node_identity import schema
from guduu_node_identity.number_log import verify
from guduu_node_identity.number_policy import reserved_reason
from guduu_node_identity.number_pool import (FREEZE_SECONDS, changes, frozen, install_pool, placeholder, pool, rebind,
                                             release_expired)
from guduu_node_identity.number_registry import NumberRegistry
from guduu_node_identity.people import ensure_person, metadata, people

KEPT = '58213'


@pytest.fixture
def ledger(tmp_path):
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    with sqlite3.connect(registry.path) as conn:
        conn.execute('INSERT INTO registry_reserved VALUES(?,?)', (KEPT, 'core'))
    return registry, Ed25519PrivateKey.generate()


def test_a_kept_number_is_given_once_and_logged(ledger):
    registry, key = ledger
    assert not reserved_reason(KEPT)
    given = registry.give_kept('app.example.com', 'kept-1', [KEPT], key.private_bytes_raw(), now=100)
    assert given['payload'] == {'version': 1, 'policy': 'guduu-number-v1', 'node': 'app.example.com',
                                'batch': 'kept-1', 'numbers': [KEPT]}
    assert registry.give_kept('app.example.com', 'kept-1', [KEPT], key.private_bytes_raw()) == given
    with pytest.raises(ValueError, match='BATCH_CONFLICT'):
        registry.give_kept('other.example.com', 'kept-1', [KEPT], key.private_bytes_raw())
    with pytest.raises(ValueError, match='NUMBER_ALREADY_GIVEN'):
        registry.give_kept('other.example.com', 'kept-2', [KEPT], key.private_bytes_raw())
    with sqlite3.connect(registry.path) as conn:
        assert not conn.execute('SELECT 1 FROM registry_reserved WHERE number=?', (KEPT,)).fetchone()
    log = registry.log()
    assert log['entries'][-1]['pool']['payload']['numbers'] == [KEPT] and log['entries'][-1]['at'] == 100
    public = key.public_key().public_bytes_raw().hex()
    assert verify(log['entries'], public)['numbers'] == 1


def test_only_kept_numbers_can_be_given(ledger):
    registry, key = ledger
    free = next(str(n) for n in range(10000, 100000) if not reserved_reason(str(n)) and str(n) != KEPT)
    for numbers, error in (([free], 'NUMBER_NOT_KEPT'), (['1234'], 'INVALID_BATCH'), ([], 'INVALID_BATCH'),
                           ([KEPT, KEPT], 'INVALID_BATCH')):
        with pytest.raises(ValueError, match=error):
            registry.give_kept('app.example.com', 'kept-x', numbers, key.private_bytes_raw())
    with sqlite3.connect(registry.path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM registry_log').fetchone()[0] == 0


def node_with_accounts(registry, key):
    engine = create_engine('sqlite://')
    schema.install_schema(engine)
    metadata.create_all(engine)
    public = key.public_key().public_bytes_raw()
    install_pool(engine, registry.issue('app.example.com', 'b1', 3, key.private_bytes_raw()), 'app.example.com', public)
    with engine.begin() as conn:
        for address, name in (('owner', ''), ('friend', 'Friend')):
            conn.execute(insert(schema.account).values(address=address, kind='person', custody='node', issuer='app.example.com',
                                                       display_name=name, status='active', created_at=1))
            ensure_person(conn, address, name)
    return engine, public


def test_an_account_moves_to_a_given_number_and_the_old_one_is_frozen(ledger):
    registry, key = ledger
    engine, public = node_with_accounts(registry, key)
    with engine.connect() as conn:
        old = conn.execute(select(people.c.number).where(people.c.address == 'owner')).scalar_one()
    with pytest.raises(ValueError, match='NUMBER_NOT_IN_POOL'):
        rebind(engine, 'owner', KEPT, 'core number')
    install_pool(engine, registry.give_kept('app.example.com', 'kept-1', [KEPT], key.private_bytes_raw()), 'app.example.com', public)
    with pytest.raises(ValueError, match='REASON_REQUIRED'):
        rebind(engine, 'owner', KEPT, ' ')
    assert rebind(engine, 'owner', KEPT, 'core number', now=1000) == old
    assert rebind(engine, 'owner', KEPT, 'core number', now=1001) == KEPT
    with engine.connect() as conn:
        person = conn.execute(select(people).where(people.c.address == 'owner')).mappings().one()
        assert person['number'] == KEPT and person['revision'] == 2
        # A number that only stood in for a name follows the change.
        assert person['nickname'] == KEPT
        assert conn.execute(select(schema.account.c.display_name).where(schema.account.c.address == 'owner')).scalar_one() == KEPT
        assert conn.execute(select(pool.c.owner).where(pool.c.number == KEPT)).scalar_one() == 'owner'
        # A placeholder owner keeps even an older identity service from handing the old number out.
        assert conn.execute(select(pool.c.owner).where(pool.c.number == old)).scalar_one() == placeholder(old, 1000 + FREEZE_SECONDS)
        assert conn.execute(select(frozen.c.until).where(frozen.c.number == old)).scalar_one() == 1000 + FREEZE_SECONDS
        assert [tuple(r) for r in conn.execute(select(changes.c.address, changes.c.old, changes.c.new, changes.c.reason))] == [
            ('owner', old, KEPT, 'core number')]
    with pytest.raises(ValueError, match='NUMBER_TAKEN'):
        rebind(engine, 'friend', KEPT, 'take it')


def test_a_frozen_number_goes_to_nobody_else(ledger):
    registry, key = ledger
    engine, public = node_with_accounts(registry, key)
    install_pool(engine, registry.give_kept('app.example.com', 'kept-1', [KEPT], key.private_bytes_raw()), 'app.example.com', public)
    with engine.connect() as conn:
        old = conn.execute(select(people.c.number).where(people.c.address == 'owner')).scalar_one()
    rebind(engine, 'owner', KEPT, 'core number')
    with pytest.raises(ValueError, match='NUMBER_FROZEN'):
        rebind(engine, 'friend', old, 'wants the old one')
    with engine.begin() as conn:
        conn.execute(insert(schema.account).values(address='new', kind='person', custody='node', issuer='app.example.com',
                                                   display_name='New', status='active', created_at=1))
        # Three numbers in the first block: owner's old one is frozen, friend holds one, one is free.
        assert ensure_person(conn, 'new', 'New')['number'] not in (old, KEPT)
        conn.execute(insert(schema.account).values(address='late', kind='person', custody='node', issuer='app.example.com',
                                                   display_name='Late', status='active', created_at=1))
    with pytest.raises(RuntimeError, match='EXHAUSTED'):
        with engine.begin() as conn:
            ensure_person(conn, 'late', 'Late')


def test_the_old_number_goes_free_when_its_90_days_are_over(ledger):
    registry, key = ledger
    engine, public = node_with_accounts(registry, key)
    install_pool(engine, registry.give_kept('app.example.com', 'kept-1', [KEPT], key.private_bytes_raw()), 'app.example.com', public)
    with engine.connect() as conn:
        old = conn.execute(select(people.c.number).where(people.c.address == 'owner')).scalar_one()
    rebind(engine, 'owner', KEPT, 'core number', now=1000)
    with engine.begin() as conn:
        assert release_expired(conn, 1000 + FREEZE_SECONDS - 1) == []
        assert release_expired(conn, 1000 + FREEZE_SECONDS) == [old]
        assert conn.execute(select(pool.c.owner).where(pool.c.number == old)).scalar_one() is None
        assert conn.execute(select(frozen)).all() == []
    # The friend can now take it; the release also runs inside rebind itself.
    assert rebind(engine, 'friend', old, 'asked for it', now=1000 + FREEZE_SECONDS + 1) != old
