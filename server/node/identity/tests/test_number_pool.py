# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
from concurrent.futures import ThreadPoolExecutor
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature
from sqlalchemy import create_engine,insert,select,update
import pytest
from guduu_node_identity.number_registry import NumberRegistry
from guduu_node_identity.number_policy import reserved_reason
from guduu_node_identity.number_pool import install_pool,pool
from guduu_node_identity.people import metadata,ensure_person,people
from guduu_node_identity import schema

@pytest.fixture
def registry(tmp_path):
    r=NumberRegistry(tmp_path/'global.sqlite');r.install()
    return r,Ed25519PrivateKey.generate()

@pytest.mark.parametrize('number,reason',[('12','short'),('1234','short'),('12333','repeated_digit'),('11111','repeated_digit'),('121212','repeated_block'),('851226','birthday'),('930114','birthday'),('19851226','birthday'),('12332',''),('12345','sequential'),('12346',''),('851332','')])
def test_reserved_policy(number,reason): assert reserved_reason(number)==reason

def test_concurrent_nodes_global_unique_replay_legacy_and_reserves(registry):
    r,key=registry; r.register_legacy('old',[{'number':'123456789012','address':'a'}])
    r.register_legacy('old',[{'number':'123456789012','address':'a'}])
    with pytest.raises(ValueError,match='CONFLICT'):r.register_legacy('other',[{'number':'123456789012','address':'b'}])
    def issue(i):return r.issue('node'+str(i),'batch'+str(i),100,key.private_bytes_raw())
    with ThreadPoolExecutor(max_workers=4) as executor:results=list(executor.map(issue,range(4)))
    numbers=[n for result in results for n in result['payload']['numbers']]
    assert len(numbers)==len(set(numbers))==400
    assert all(len(n)==5 and not reserved_reason(n) for n in numbers)
    assert issue(0)==results[0]
    assigned=results[0]["payload"]["numbers"][0]
    r.register_legacy("node0",[{"number":assigned,"address":"assigned"}])
    r.register_legacy("node0",[{"number":assigned,"address":"assigned"}])
    with pytest.raises(ValueError,match="CONFLICT"):r.register_legacy("node0",[{"number":assigned,"address":"impostor"}])
    with r.connect() as conn:
        for n in ['11111','851226','930114','19851226']:
            assert conn.execute('select reason from registry_reserved where number=?',(n,)).fetchone()
    with pytest.raises(ValueError,match='BATCH_CONFLICT'):r.issue('other','batch0',100,key.private_bytes_raw())

def test_pool_signature_binding_consumption_rollback_and_legacy(registry):
    r,key=registry;envelope=r.issue('test','b1',2,key.private_bytes_raw())
    e=create_engine('sqlite://');schema.install_schema(e);metadata.create_all(e)
    with pytest.raises(ValueError):install_pool(e,envelope,'wrong',key.public_key().public_bytes_raw())
    modified=json.loads(json.dumps(envelope));modified['payload']['numbers'][0]='12345'
    with pytest.raises(InvalidSignature):install_pool(e,modified,'test',key.public_key().public_bytes_raw())
    install_pool(e,envelope,'test',key.public_key().public_bytes_raw());install_pool(e,envelope,'test',key.public_key().public_bytes_raw())
    with e.begin() as c:
        for a in ['a','b','c','old']:c.execute(insert(schema.account).values(address=a,kind='person',custody='node',issuer='test',display_name=a,status='active',created_at=1))
        c.execute(insert(people).values(address='old',number='123456789012',nickname='old',nickname_key='old'))
        assert ensure_person(c,'old','old')['number']=='123456789012'
    with e.connect() as c:
        tx=c.begin();n=ensure_person(c,'a','a')['number'];tx.rollback()
    with e.begin() as c:
        assert ensure_person(c,'a','a')['number']==n
        assert ensure_person(c,'a','a')['number']==n
        assert ensure_person(c,'b','b')['number']!=n
    with pytest.raises(RuntimeError,match='EXHAUSTED'):
        with e.begin() as c:ensure_person(c,'c','c')
    with e.connect() as c:assert len(c.execute(select(pool).where(pool.c.owner.is_not(None))).all())==2

def test_unconfigured_pool_never_locally_allocates():
    e=create_engine('sqlite://');schema.install_schema(e);metadata.create_all(e)
    with e.begin() as c:c.execute(insert(schema.account).values(address='a',kind='person',custody='node',issuer='test',display_name='a',status='active',created_at=1))
    with pytest.raises(RuntimeError,match='UNAVAILABLE'):
        with e.begin() as c:ensure_person(c,'a','a')


def test_numbers_kept_by_hand_are_never_issued(tmp_path):
    """A core or gift number kept in registry_reserved stays out of every block, even if no rule marks it."""
    import json
    import sqlite3
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from guduu_node_identity.number_policy import reserved_reason
    from guduu_node_identity.number_registry import NumberRegistry
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    free = [str(n) for n in range(10000, 100000) if not reserved_reason(str(n))]
    left = free[:25]
    with sqlite3.connect(registry.path) as conn:
        conn.executemany('INSERT INTO registry_reserved VALUES(?,?)', [(n, 'core') for n in free[25:]])
    pool = registry.issue('home.example.com', 'b1', 20, Ed25519PrivateKey.generate().private_bytes_raw())
    numbers = json.loads(json.dumps(pool))['payload']['numbers']
    assert len(numbers) == 20 and set(numbers) <= set(left)
