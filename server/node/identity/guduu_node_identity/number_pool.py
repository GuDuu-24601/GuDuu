# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed operator-installed pools; consumed in the same transaction as account creation."""
import base64
import hashlib
import time
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import MetaData, Table, Column, String, Integer, BigInteger, select, insert, update, delete, inspect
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
# A number taken off an account is not given to anyone else for 90 days, so nobody who
# still has the old number reaches its new owner.
FREEZE_SECONDS = 90 * 86400
KEPT_BATCH_MOST = 100  # HQ gives kept numbers (core, gift) in batches of at most this many.
frozen = Table('identity_number_frozen', metadata,
    Column('number', String(12), primary_key=True), Column('until', BigInteger, nullable=False))
changes = Table('identity_number_changes', metadata,
    Column('id', Integer, primary_key=True, autoincrement=True), Column('at', BigInteger, nullable=False),
    Column('address', String(44), nullable=False), Column('old', String(12)), Column('new', String(12), nullable=False),
    Column('reason', String(200), nullable=False))


def install_pool(engine, envelope, node, public_key):
    if set(envelope) != {'payload','signature'}: raise ValueError('INVALID_POOL')
    payload = envelope['payload']; raw = canonical(payload)
    Ed25519PublicKey.from_public_bytes(public_key).verify(base64.b64decode(envelope['signature'], validate=True), raw)
    if (set(payload) != {'version','policy','node','batch','numbers'} or payload['version'] != 1 or payload['policy'] != POLICY or
            payload['node'] != node or not isinstance(payload['batch'], str) or not 1 <= len(payload['batch']) <= 100 or
            not isinstance(payload['numbers'], list) or not 1 <= len(payload['numbers']) <= 10000 or
            # Numbers the rules keep (good numbers) only arrive as a small batch HQ gave by hand.
            (len(payload['numbers']) > KEPT_BATCH_MOST and any(reserved_reason(n) for n in payload['numbers']))
            or len(set(payload['numbers'])) != len(payload['numbers'])):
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
        free = select(pool.c.number).where(pool.c.owner.is_(None))
        if inspect(conn).has_table(frozen.name):
            free = free.where(pool.c.number.not_in(select(frozen.c.number).where(frozen.c.until > int(time.time()))))
        row = conn.execute(free.order_by(pool.c.batch, pool.c.position).limit(1).with_for_update(skip_locked=True)).first()
        if not row: raise RuntimeError('NUMBER_POOL_EXHAUSTED')
        result = conn.execute(update(pool).where(pool.c.number == row.number, pool.c.owner.is_(None)).values(owner=address))
        if result.rowcount == 1: return row.number
    raise RuntimeError('NUMBER_ALLOCATION_BUSY')


def placeholder(number, until):
    """The pool owner a frozen number carries. It looks taken to every version of allocate,
    including identity services older than the freeze table, until release_expired clears it."""
    return 'frozen-%s-until-%s' % (number, time.strftime('%Y%m%d', time.gmtime(until)))


def release_expired(conn, now):
    """Free numbers whose 90 days are over: drop the freeze and the placeholder owner."""
    if not inspect(conn).has_table(frozen.name):
        return []
    done = conn.execute(select(frozen.c.number).where(frozen.c.until <= now)).scalars().all()
    for number in done:
        conn.execute(update(pool).where(pool.c.number == number, pool.c.owner.like('frozen-%')).values(owner=None))
        conn.execute(delete(frozen).where(frozen.c.number == number))
    return done


def rebind(engine, address, number, reason, now=None):
    """Operator action: give an account another number from this node's pool. The old number
    is frozen for 90 days and the change is recorded. Friends and chats follow the account
    address, so they stay. Returns the old number."""
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 200:
        raise ValueError('REASON_REQUIRED')
    now = int(time.time()) if now is None else now
    from .people import people, normalize_name
    from .schema import account
    metadata.create_all(engine)  # Explicit operator action, never at startup.
    with engine.begin() as conn:
        release_expired(conn, now)
        person = conn.execute(select(people).where(people.c.address == address).with_for_update()).mappings().first()
        if not person: raise ValueError('ACCOUNT_NOT_FOUND')
        old = person['number']
        if old == number: return old
        row = conn.execute(select(pool).where(pool.c.number == number).with_for_update()).mappings().first()
        if not row: raise ValueError('NUMBER_NOT_IN_POOL')
        if conn.execute(select(frozen.c.number).where(frozen.c.number == number, frozen.c.until > now)).first():
            raise ValueError('NUMBER_FROZEN')
        if row['owner'] is not None or conn.execute(select(people.c.address).where(people.c.number == number)).first():
            raise ValueError('NUMBER_TAKEN')
        until = now + FREEZE_SECONDS
        # The old number keeps a placeholder owner, so no identity service hands it out early.
        conn.execute(update(pool).where(pool.c.owner == address).values(owner=placeholder(old, until)))
        conn.execute(delete(frozen).where(frozen.c.number.in_([old, number])))
        conn.execute(insert(frozen).values(number=old, until=until))
        conn.execute(update(pool).where(pool.c.number == number).values(owner=address))
        values = {'number': number, 'revision': people.c.revision + 1}
        if person['nickname'] == old:  # The number was standing in for a name.
            values.update(nickname=number, nickname_key=normalize_name(number))
            conn.execute(update(account).where(account.c.address == address, account.c.display_name == old).values(display_name=number))
        conn.execute(update(people).where(people.c.address == address).values(**values))
        conn.execute(insert(changes).values(at=now, address=address, old=old, new=number, reason=reason.strip()))
    return old
