# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed operator-installed pools; consumed in the same transaction as account creation."""
import base64
import hashlib
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import MetaData, Table, Column, String, Integer, select, insert, update, inspect
from .number_policy import POLICY, reserved_reason
from .number_registry import canonical

metadata = MetaData()
settings = Table('identity_number_authority', metadata,
    Column('id', Integer, primary_key=True), Column('node', String(255), nullable=False),
    Column('key', String(64), nullable=False))
batches = Table('identity_number_batches', metadata,
    Column('batch', String(100), primary_key=True), Column('digest', String(64), nullable=False))
pool = Table('identity_number_pool', metadata,
    Column('number', String(12), primary_key=True), Column('batch', String(100), nullable=False),
    Column('position', Integer, nullable=False), Column('owner', String(44), unique=True))


def install_pool(engine, envelope, node, public_key):
    if set(envelope) != {'payload','signature'}: raise ValueError('INVALID_POOL')
    payload = envelope['payload']; raw = canonical(payload)
    Ed25519PublicKey.from_public_bytes(public_key).verify(base64.b64decode(envelope['signature'], validate=True), raw)
    if (set(payload) != {'version','policy','node','batch','numbers'} or payload['version'] != 1 or payload['policy'] != POLICY or
            payload['node'] != node or not isinstance(payload['batch'], str) or not 1 <= len(payload['batch']) <= 100 or
            not isinstance(payload['numbers'], list) or not 1 <= len(payload['numbers']) <= 10000 or
            any(reserved_reason(n) for n in payload['numbers']) or len(set(payload['numbers'])) != len(payload['numbers'])):
        raise ValueError('INVALID_POOL')
    metadata.create_all(engine)  # Explicit operator installation, never at startup.
    from .people import people
    digest = hashlib.sha256(raw).hexdigest()
    with engine.begin() as conn:
        current = conn.execute(select(settings)).mappings().first()
        expected = {'id': 1, 'node': node, 'key': public_key.hex()}
        if current and dict(current) != expected: raise ValueError('AUTHORITY_CHANGED')
        if not current: conn.execute(insert(settings).values(**expected))
        previous = conn.execute(select(batches.c.digest).where(batches.c.batch == payload['batch'])).scalar_one_or_none()
        if previous:
            if previous != digest: raise ValueError('BATCH_CHANGED')
            return
        if inspect(conn).has_table(people.name) and conn.execute(select(people.c.number).where(people.c.number.in_(payload['numbers'])).limit(1)).first():
            raise ValueError('LEGACY_POOL_CONFLICT')
        conn.execute(insert(batches).values(batch=payload['batch'], digest=digest))
        conn.execute(insert(pool), [{'number': n, 'batch':payload['batch'], 'position':i, 'owner':None} for i,n in enumerate(payload['numbers'])])


def allocate(conn, address):
    if not inspect(conn).has_table(pool.name): raise RuntimeError('NUMBER_POOL_UNAVAILABLE')
    from .schema import account
    node = conn.execute(select(settings.c.node).where(settings.c.id == 1)).scalar_one_or_none()
    issuer = conn.execute(select(account.c.issuer).where(account.c.address == address)).scalar_one()
    if not node or node != issuer: raise RuntimeError('NUMBER_POOL_NODE_MISMATCH')
    existing = conn.execute(select(pool.c.number).where(pool.c.owner == address)).scalar_one_or_none()
    if existing: return existing
    for _ in range(16):
        row = conn.execute(select(pool.c.number).where(pool.c.owner.is_(None)).order_by(pool.c.batch, pool.c.position).limit(1).with_for_update(skip_locked=True)).first()
        if not row: raise RuntimeError('NUMBER_POOL_EXHAUSTED')
        result = conn.execute(update(pool).where(pool.c.number == row.number, pool.c.owner.is_(None)).values(owner=address))
        if result.rowcount == 1: return row.number
    raise RuntimeError('NUMBER_ALLOCATION_BUSY')
