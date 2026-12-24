# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Node-local TOTP. Explicit schema installation; no authentication data in cookies.

RFC 6238 SHA-1 / six digits / 30 seconds. Every verification serializes on the
account factor row, including failed attempts, enrollment and recovery consumption.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import BigInteger, Boolean, Column, Integer, LargeBinary, MetaData, String, Table, inspect, select, update

from .schema import SchemaError
from .service import IdentityError
from .settings import _derive

metadata = MetaData()
factors = Table('identity_mfa_factor', metadata,
    Column('address', String(44), primary_key=True),
    Column('generation', Integer, nullable=False),
    Column('enabled', Boolean, nullable=False),
    Column('secret', LargeBinary, nullable=False),
    Column('counter', BigInteger, nullable=False),
    Column('attempt_window', BigInteger, nullable=False),
    Column('attempts', Integer, nullable=False))
challenges = Table('identity_mfa_challenge', metadata,
    Column('digest', String(64), primary_key=True),
    Column('address', String(44), nullable=False, index=True),
    Column('generation', Integer, nullable=False),
    Column('purpose', String(16), nullable=False),
    Column('binding', String(64), nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('used', Boolean, nullable=False),
    Column('payload', LargeBinary, nullable=False))
recovery = Table('identity_mfa_recovery', metadata,
    Column('digest', String(64), primary_key=True),
    Column('address', String(44), nullable=False, index=True),
    Column('generation', Integer, nullable=False),
    Column('used', Boolean, nullable=False))


def install_schema(engine):
    metadata.create_all(engine)
    validate_schema(engine)


def validate_schema(engine):
    inspector = inspect(engine)
    for table in metadata.tables.values():
        if not inspector.has_table(table.name) or not set(table.columns.keys()) <= {c['name'] for c in inspector.get_columns(table.name)}:
            raise SchemaError('Explicit MFA schema installation is required')


def installed(engine):
    # Any partial installation must fail closed, including when enrollment is off.
    names = set(inspect(engine).get_table_names())
    return bool(names.intersection(metadata.tables))


def totp(secret: bytes, counter: int) -> str:
    digest = hmac.new(secret, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 15
    value = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7fffffff
    return f'{value % 1000000:06d}'


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _invalid():
    return IdentityError('IDENTITY_MFA_INVALID', 'mfa.invalid', 400)


class Mfa:
    def __init__(self, engine, settings):
        validate_schema(engine)
        self.engine = engine
        self.cipher = AESGCM(_derive(settings.master_key, 'mfa-v1'))
        self.version = settings.master_key_version

    def seal(self, address, value):
        nonce = secrets.token_bytes(12)
        aad = f'mfa-v1|{self.version}|{address}'.encode()
        return nonce + self.cipher.encrypt(nonce, json.dumps(value).encode(), aad)

    def open(self, address, value):
        try:
            aad = f'mfa-v1|{self.version}|{address}'.encode()
            return json.loads(self.cipher.decrypt(value[:12], value[12:], aad))
        except Exception:
            raise IdentityError('IDENTITY_MFA_UNAVAILABLE', 'mfa.unavailable', 503) from None

    def state(self, address):
        with self.engine.connect() as conn:
            row = conn.execute(select(factors.c.generation, factors.c.enabled).where(factors.c.address == address)).first()
            return (row.generation, row.enabled) if row else (0, False)

    def _row(self, conn, address):
        # Atomic insert-if-absent then UPDATE provides a row lock on PostgreSQL
        # and the write lock on SQLite. Never implement locking via read/overwrite.
        if self.engine.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert
        elif self.engine.dialect.name == 'sqlite':
            from sqlalchemy.dialects.sqlite import insert
        else:
            raise SchemaError('Unsupported MFA database')
        conn.execute(insert(factors).values(address=address, generation=0, enabled=False,
            secret=b'', counter=-1, attempt_window=0, attempts=0).on_conflict_do_nothing())
        conn.execute(update(factors).where(factors.c.address == address).values(generation=factors.c.generation))
        return conn.execute(select(factors).where(factors.c.address == address)).mappings().one()

    def challenge(self, address, binding, now, *, purpose='login', context=None):
        token = secrets.token_urlsafe(32)
        with self.engine.begin() as conn:
            row = self._row(conn, address)
            if purpose not in ('login', 'enroll') or (purpose == 'enroll' and row.enabled) or (purpose == 'login' and not row.enabled):
                raise _invalid()
            payload = dict(context=context or {})
            if purpose == 'enroll':
                payload['secret'] = base64.b32encode(secrets.token_bytes(20)).decode()
                payload['codes'] = [secrets.token_hex(10) for _ in range(8)]
            # Bound retained sensitive staging data; invalidate older enrollments.
            conn.execute(challenges.delete().where(challenges.c.expires_at < now))
            if purpose == 'enroll':
                conn.execute(challenges.delete().where(challenges.c.address == address, challenges.c.purpose == 'enroll'))
            conn.execute(challenges.insert().values(digest=_hash(token), address=address,
                generation=row.generation, purpose=purpose, binding=_hash(binding), expires_at=now + 300,
                used=False, payload=self.seal(address, payload)))
        return token, payload

    def enrollment(self, token, binding, address, now):
        with self.engine.connect() as conn:
            row = conn.execute(select(challenges).where(challenges.c.digest == _hash(token),
                challenges.c.address == address, challenges.c.purpose == 'enroll',
                challenges.c.used.is_(False), challenges.c.expires_at > now)).mappings().first()
            if not row or not hmac.compare_digest(row.binding, _hash(binding)) or self.state(address) != (row.generation, False):
                raise _invalid()
            return self.open(address, row.payload)

    def cancel_enrollment(self, token, address):
        with self.engine.begin() as conn:
            conn.execute(challenges.delete().where(challenges.c.digest == _hash(token),
                challenges.c.address == address, challenges.c.purpose == 'enroll'))

    def login_pending(self, token, binding, now):
        """Read-only check; only the current browser's live login may show the form."""
        if not isinstance(token, str) or len(token) > 128:
            return False
        with self.engine.connect() as conn:
            row = conn.execute(select(challenges.c.binding).join(
                factors, factors.c.address == challenges.c.address).where(
                challenges.c.digest == _hash(token), challenges.c.purpose == 'login',
                challenges.c.used.is_(False), challenges.c.expires_at > now,
                challenges.c.generation == factors.c.generation,
                factors.c.enabled.is_(True))).first()
            return bool(row and hmac.compare_digest(row.binding, _hash(binding)))

    def _credential(self, conn, row, code, now):
        if isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit():
            secret = base64.b32decode(self.open(row.address, row.secret)['secret'])
            for counter in (now // 30, now // 30 - 1, now // 30 + 1):
                if counter > row.counter and hmac.compare_digest(totp(secret, counter), code):
                    conn.execute(update(factors).where(factors.c.address == row.address).values(counter=counter))
                    return True
        elif isinstance(code, str) and len(code) == 20:
            result = conn.execute(update(recovery).where(recovery.c.address == row.address,
                recovery.c.generation == row.generation, recovery.c.digest == _hash(code.lower()),
                recovery.c.used.is_(False)).values(used=True))
            return result.rowcount == 1
        return False

    def _attempt(self, conn, row, now):
        window = now // 600
        count = row.attempts + 1 if row.attempt_window == window else 1
        conn.execute(update(factors).where(factors.c.address == row.address).values(attempt_window=window, attempts=count))
        return count <= 10

    def verify(self, token, binding, code, now, *, purpose='login', address=None):
        if not isinstance(token, str) or len(token) > 128:
            raise _invalid()
        outcome = None
        with self.engine.begin() as conn:
            candidate = conn.execute(select(challenges.c.address).where(challenges.c.digest == _hash(token))).scalar_one_or_none()
            if candidate is not None and (address is None or candidate == address):
                row = self._row(conn, candidate)
                challenge = conn.execute(select(challenges).where(challenges.c.digest == _hash(token))).mappings().one_or_none()
                if (challenge and not challenge.used and challenge.expires_at > now and
                    challenge.generation == row.generation and challenge.purpose == purpose and
                    hmac.compare_digest(challenge.binding, _hash(binding)) and self._attempt(conn, row, now)):
                    payload = self.open(candidate, challenge.payload)
                    if purpose == 'enroll' and not row.enabled:
                        secret = base64.b32decode(payload['secret'])
                        counter = next((n for n in (now // 30, now // 30 - 1, now // 30 + 1)
                            if isinstance(code, str) and code.isascii() and hmac.compare_digest(totp(secret, n), code)), None)
                        if counter is not None:
                            generation = row.generation + 1
                            conn.execute(update(factors).where(factors.c.address == candidate).values(
                                enabled=True, generation=generation, secret=self.seal(candidate, {'secret': payload['secret']}), counter=counter))
                            conn.execute(recovery.delete().where(recovery.c.address == candidate))
                            conn.execute(recovery.insert(), [dict(address=candidate, generation=generation, digest=_hash(c), used=False) for c in payload['codes']])
                            outcome = (candidate, generation, {})
                    elif purpose == 'login' and row.enabled and self._credential(conn, row, code, now):
                        outcome = (candidate, row.generation, payload['context'])
                    if outcome:
                        conn.execute(update(challenges).where(challenges.c.digest == challenge.digest).values(used=True, payload=b''))
        # Failure must commit attempts rather than roll them back with an exception.
        if outcome is None:
            raise _invalid()
        return outcome

    def disable(self, address, generation, code, now):
        outcome = None
        with self.engine.begin() as conn:
            row = self._row(conn, address)
            if row.enabled and row.generation == generation and self._attempt(conn, row, now) and self._credential(conn, row, code, now):
                outcome = row.generation + 1
                conn.execute(update(factors).where(factors.c.address == address).values(enabled=False, generation=outcome, secret=b'', counter=-1))
                conn.execute(recovery.delete().where(recovery.c.address == address))
                conn.execute(challenges.delete().where(challenges.c.address == address))
        if outcome is None:
            raise _invalid()
        return outcome
