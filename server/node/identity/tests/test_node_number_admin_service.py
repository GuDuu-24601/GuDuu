# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The HQ console's signed channel to an official node: find a person, install a gift, change a number."""
import json
import secrets
import sqlite3
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, insert, select
from sqlalchemy.pool import StaticPool

from guduu_node_identity import schema
from guduu_node_identity.node_number_admin_service import DOMAIN, PATH, create_node_admin_app
from guduu_node_identity.number_admin_service import response_signature, sign
from guduu_node_identity.number_policy import reserved_reason
from guduu_node_identity.number_pool import frozen, install_pool, pool
from guduu_node_identity.number_registry import NumberRegistry
from guduu_node_identity.people import ensure_person, metadata, people

NODE, AUDIENCE, KEY = 'app.example.com', 'http://10.0.0.7:8093', bytes(range(32))
GOOD = '58888'  # A number the rules keep: only HQ gives it, by hand.


@pytest.fixture
def node(tmp_path):
    registry = NumberRegistry(tmp_path / 'registry.sqlite')
    registry.install()
    with sqlite3.connect(registry.path) as conn:  # Install keeps the rules' good numbers already.
        assert conn.execute('SELECT 1 FROM registry_reserved WHERE number=?', (GOOD,)).fetchone()
    signer = Ed25519PrivateKey.generate()
    engine = create_engine('sqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
    schema.install_schema(engine)
    metadata.create_all(engine)
    install_pool(engine, registry.issue(NODE, 'b1', 3, signer.private_bytes_raw()), NODE,
                 signer.public_key().public_bytes_raw())
    with engine.begin() as conn:
        for address, mail in (('owner', 'Owner@Example.com'), ('friend', 'friend@example.com')):
            conn.execute(insert(schema.account).values(address=address, kind='person', custody='node', issuer=NODE,
                                                       display_name='', status='active', created_at=1))
            conn.execute(insert(schema.email).values(email=mail.lower(), address=address, verified_at=1))
            ensure_person(conn, address, '')
    app = create_node_admin_app(engine, NODE, KEY, AUDIENCE, str(tmp_path / 'nonces.sqlite'))
    return app.test_client(), engine, registry, signer


def call(client, action, args, actor='admin-1', key=KEY, nonce=None, headers=None):
    raw = json.dumps({'actor': actor, 'action': action, 'args': args}).encode()
    stamp, nonce = str(int(time.time())), nonce or secrets.token_hex(16)
    response = client.post(PATH, data=raw, headers={
        'X-GuDuu-Management-Time': stamp, 'X-GuDuu-Management-Nonce': nonce,
        'X-GuDuu-Management-Signature': sign(key, AUDIENCE, stamp, nonce, raw, DOMAIN, PATH), **(headers or {})})
    if response.status_code in (200, 400, 503):
        assert response.headers['X-GuDuu-Management-Response'] == response_signature(KEY, nonce, response.data, DOMAIN)
    return response


def test_only_signed_requests_from_the_console_are_answered(node):
    client, *_ = node
    assert call(client, 'pool', {}, key=bytes(32)).status_code == 401
    client.set_cookie('session', 'x')  # The test client writes the Cookie header itself.
    assert call(client, 'pool', {}).status_code == 401
    client.delete_cookie('session')
    assert call(client, 'pool', {}, headers={'Origin': 'https://evil.example'}).status_code == 401
    nonce = secrets.token_hex(16)
    assert call(client, 'pool', {}, nonce=nonce).status_code == 200
    assert call(client, 'pool', {}, nonce=nonce).status_code == 409
    # The HQ ledger's channel signs a different domain and path: its signature does not open this one.
    raw = json.dumps({'actor': 'a', 'action': 'pool', 'args': {}}).encode()
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    assert client.post(PATH, data=raw, headers={'X-GuDuu-Management-Time': stamp, 'X-GuDuu-Management-Nonce': nonce,
                                                'X-GuDuu-Management-Signature': sign(KEY, AUDIENCE, stamp, nonce, raw)}).status_code == 401
    assert call(client, 'delete_everything', {}).get_json() == {'error': 'INVALID_REQUEST'}


def test_a_person_is_found_by_email_or_address(node):
    client, engine, *_ = node
    found = call(client, 'person', {'email': ' owner@EXAMPLE.com '}).get_json()
    assert found['address'] == 'owner' and found['email'] == 'owner@example.com' and len(found['number']) == 5
    assert call(client, 'person', {'address': 'friend'}).get_json()['email'] == 'friend@example.com'
    assert call(client, 'person', {'email': 'nobody@example.com'}).get_json() == {'error': 'ACCOUNT_NOT_FOUND'}
    summary = call(client, 'pool', {}).get_json()
    assert summary['total'] == 3 and summary['owned'] == 2 and summary['frozen'] == 0 and len(summary['next_free']) == 1


def test_a_gift_number_is_installed_and_bound_with_a_reason(node):
    client, engine, registry, signer = node
    assert reserved_reason(GOOD)
    gift = registry.give_kept(NODE, 'gift-1', [GOOD], signer.private_bytes_raw())
    other = Ed25519PrivateKey.generate()
    forged = {'payload': gift['payload'], 'signature': registry.give_kept(NODE, 'gift-1', [GOOD], other.private_bytes_raw())['signature']}
    assert call(client, 'install', {'pool': forged}).status_code in (400, 503)
    assert call(client, 'install', {'pool': gift}).get_json() == {'batch': 'gift-1', 'numbers': [GOOD]}
    assert call(client, 'install', {'pool': gift}).status_code == 200  # The same batch again is harmless.
    old = call(client, 'person', {'address': 'owner'}).get_json()['number']
    assert call(client, 'rebind', {'address': 'owner', 'number': GOOD}).get_json() == {'error': 'REASON_REQUIRED'}
    changed = call(client, 'rebind', {'address': 'owner', 'number': GOOD, 'note': 'Birthday gift'}, actor='root').get_json()
    assert changed == {'address': 'owner', 'old': old, 'new': GOOD}
    assert call(client, 'rebind', {'address': 'friend', 'number': old, 'note': 'x'}).get_json() == {'error': 'NUMBER_FROZEN'}
    assert call(client, 'rebind', {'address': 'friend', 'number': GOOD, 'note': 'x'}).get_json() == {'error': 'NUMBER_TAKEN'}
    records = call(client, 'changes', {'after': 0}).get_json()['records']
    assert [(r['address'], r['old'], r['new'], r['reason']) for r in records] == [('owner', old, GOOD, 'Birthday gift (root)')]
    with engine.connect() as conn:
        assert conn.execute(select(people.c.number).where(people.c.address == 'owner')).scalar_one() == GOOD
        assert conn.execute(select(frozen.c.number)).scalars().all() == [old]
        assert conn.execute(select(pool.c.owner).where(pool.c.number == old)).scalar_one().startswith('frozen-%s-until-' % old)
    assert call(client, 'pool', {}).get_json()['frozen'] == 1


def test_ordinary_batches_still_refuse_good_numbers(node):
    _, engine, registry, signer = node
    numbers = [str(n) for n in range(10000, 10101)]
    assert any(reserved_reason(n) for n in numbers)
    batch = {'version': 1, 'policy': 'guduu-number-v1', 'node': NODE, 'batch': 'big', 'numbers': numbers}
    from guduu_node_identity.number_registry import canonical
    import base64
    envelope = {'payload': batch, 'signature': base64.b64encode(signer.sign(canonical(batch))).decode()}
    with pytest.raises(ValueError, match='INVALID_POOL'):
        install_pool(engine, envelope, NODE, signer.public_key().public_bytes_raw())


class Verifier:
    """Stands in for the homeserver: a bearer names one person."""

    def account(self, token):
        from guduu_node_org.service import OrgError
        if token not in ('owner-token', 'friend-token'):
            raise OrgError('LOGIN_REQUIRED', 401)
        return token.split('-')[0]


def test_people_read_only_their_own_number_and_its_history(node, tmp_path):
    _, engine, registry, signer = node
    app = create_node_admin_app(engine, NODE, KEY, AUDIENCE, str(tmp_path / 'n2.sqlite'), verifier=Verifier())
    client = app.test_client()
    gift = registry.give_kept(NODE, 'gift-1', [GOOD], signer.private_bytes_raw())
    install_pool(engine, gift, NODE, signer.public_key().public_bytes_raw())
    old = client.get('/people/number', headers={'Authorization': 'Bearer owner-token'}).get_json()
    assert old['changes'] == [] and len(old['number']) == 5
    from guduu_node_identity.number_pool import rebind
    rebind(engine, 'owner', GOOD, 'Birthday gift (admin-1)', now=1000)
    mine = client.get('/people/number', headers={'Authorization': 'Bearer owner-token'})
    assert mine.headers['Cache-Control'] == 'no-store'
    # The operator's name stays out; a reason that only ends in brackets keeps them.
    assert mine.get_json() == {'number': GOOD, 'changes': [{'at': 1000, 'old': old['number'], 'new': GOOD, 'reason': 'Birthday gift'}]}
    assert client.get('/people/number', headers={'Authorization': 'Bearer friend-token'}).get_json()['changes'] == []
    assert client.get('/people/number', headers={'Authorization': 'Bearer nobody'}).status_code == 401
    assert client.get('/people/number').status_code == 401
    assert client.get('/people/number?address=owner', headers={'Authorization': 'Bearer owner-token'}).status_code == 401
    # The signed console channel is unchanged next to it.
    assert call(client, 'pool', {}).status_code == 200


def test_the_person_read_is_absent_without_a_homeserver(node):
    client, *_ = node
    assert client.get('/people/number', headers={'Authorization': 'Bearer owner-token'}).status_code == 404
