# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One-time local operator nomination; email authentication remains Identity-owned."""
from sqlalchemy import BigInteger, Column, MetaData, String, Table, insert, select, update
from guduu_identity import normalize_email
from .schema import account, email
from .federation_store import links

metadata = MetaData()
nomination = Table('identity_admin_bootstrap', metadata,
    Column('slot', String(16), primary_key=True),
    Column('email', String(254), nullable=False),
    Column('address', String(44), nullable=True),
    Column('claimed_at', BigInteger, nullable=True))


def validated_email(value):
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError('Invalid administrator email')
    return normalize_email(value)


def install(engine, nominated_email, operators=()):
    """Explicit deployment initialization only. Never update an existing nomination."""
    if operators:
        raise ValueError('First administrator setup cannot replace configured operators')
    normalized = validated_email(nominated_email)
    metadata.create_all(engine)
    with engine.begin() as conn:
        row = conn.execute(select(nomination)).mappings().first()
        if row:
            if row['email'] != normalized:
                raise ValueError('Administrator nomination already exists')
        else:
            conn.execute(insert(nomination).values(slot='first', email=normalized))


class AdminBootstrap:
    def __init__(self, engine, nominated_email, server_name):
        self.engine, self.email, self.server_name = engine, validated_email(nominated_email), server_name
        with engine.connect() as conn:
            row = conn.execute(select(nomination).where(nomination.c.slot == 'first')).mappings().first()
        if not row or row['email'] != self.email:
            raise ValueError('Explicit matching administrator bootstrap initialization required')

    def address(self):
        with self.engine.connect() as conn:
            return conn.execute(select(nomination.c.address).where(nomination.c.slot == 'first')).scalar()

    def claim(self, address, verified_email, now):
        # Called only after the existing email factor and any enrolled MFA succeed.
        if verified_email != self.email:
            return False
        with self.engine.begin() as conn:
            person = conn.execute(select(account).where(account.c.address == address)).mappings().first()
            owned = conn.execute(select(email.c.email).where(email.c.address == address)).scalar()
            external = conn.execute(select(links.c.address).where(links.c.address == address)).scalar()
            if (not person or person['status'] != 'active' or person['kind'] != 'person'
                    or person['issuer'] != self.server_name or owned != self.email or external):
                return False
            conn.execute(update(nomination).where(nomination.c.slot == 'first',
                nomination.c.email == self.email, nomination.c.address.is_(None)).values(
                    address=address, claimed_at=now))
            return conn.execute(select(nomination.c.address).where(nomination.c.slot == 'first')).scalar() == address
