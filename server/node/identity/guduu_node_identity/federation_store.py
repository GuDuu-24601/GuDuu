# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional federation schema; install explicitly, never migrate on startup."""
import hashlib
import json
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import BigInteger, Column, LargeBinary, ForeignKey, MetaData, String, Table, insert, select, delete, inspect
from sqlalchemy.exc import IntegrityError
from guduu_identity import CustodialKeyring, generate_account_key

from . import schema
from .settings import _derive

metadata = MetaData()
transactions = Table('identity_federation_transaction', metadata,
    Column('state_hash', String(64), primary_key=True),
    Column('binding_hash', String(64), nullable=False),
    Column('provider', String(32), nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('payload', LargeBinary, nullable=False))
links = Table('identity_federation_link', metadata,
    Column('issuer', String(255), primary_key=True),
    Column('subject', String(255), primary_key=True),
    Column('address', String(44), ForeignKey(schema.account.c.address), unique=True, nullable=False),
    Column('created_at', BigInteger, nullable=False))


def install_schema(engine):
    metadata.create_all(engine)
    validate_schema(engine)


def validate_schema(engine):
    inspector = inspect(engine)
    for table in metadata.sorted_tables:
        if not inspector.has_table(table.name) or not set(table.columns.keys()) <= {c['name'] for c in inspector.get_columns(table.name)}:
            raise schema.SchemaError('Install the optional identity federation schema explicitly')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class FederationStore:
    def __init__(self, engine, settings):
        validate_schema(engine)
        self.engine = engine
        self.settings = settings
        self.cipher = AESGCM(_derive(settings.master_key, 'federation-transactions'))

    def begin(self, provider, binding, now, *, connection=None, continuation=None):
        state, verifier, nonce = (secrets.token_urlsafe(32) for _ in range(3))
        iv = os.urandom(12)
        payload = json.dumps({'verifier': verifier, 'nonce': nonce, 'fingerprint': provider.fingerprint, 'connection': connection, 'continuation': continuation}).encode()
        encrypted = iv + self.cipher.encrypt(iv, payload, state.encode())
        with self.engine.begin() as conn:
            conn.execute(delete(transactions).where(transactions.c.expires_at <= now))
            conn.execute(insert(transactions).values(state_hash=digest(state), binding_hash=digest(binding), provider=provider.id, expires_at=now + 600, payload=encrypted))
        return state, verifier, nonce

    def consume(self, provider, state, binding, now):
        with self.engine.begin() as conn:
            blob = conn.execute(delete(transactions).where(
                transactions.c.state_hash == digest(state), transactions.c.binding_hash == digest(binding),
                transactions.c.provider == provider.id, transactions.c.expires_at > now,
            ).returning(transactions.c.payload)).scalar_one_or_none()
        if blob is None:
            raise ValueError('invalid transaction')
        payload = json.loads(self.cipher.decrypt(blob[:12], blob[12:], state.encode()))
        if payload['fingerprint'] != provider.fingerprint:
            raise ValueError('trust changed')
        return payload

    def issuer_for(self, address):
        with self.engine.connect() as conn:
            return conn.execute(select(links.c.issuer).where(links.c.address == address)).scalar_one_or_none()

    def is_external(self, address):
        return self.issuer_for(address) is not None

    def account(self, issuer, subject):
        with self.engine.connect() as conn:
            return conn.execute(select(links.c.address).where(links.c.issuer == issuer, links.c.subject == subject)).scalar_one_or_none()

    def provision(self, provider, subject, now, *, display_name="", admission=None, invitation=""):
        address = self.account(provider.issuer, subject)
        if address:
            return address
        if not provider.allow_registration:
            raise ValueError('registration disabled')
        key = generate_account_key()
        sealed = CustodialKeyring(self.settings.master_key, self.settings.master_key_version).seal(key)
        # A separate local principal; never copy a remote key or bind by email/name.
        try:
            with self.engine.begin() as conn:
                if admission:
                    admission.admit(conn, provider, subject, invitation, now)
                conn.execute(insert(schema.account).values(address=key.address, kind='person', custody='node', issuer=self.settings.server_name, display_name=display_name, status='active', created_at=now))
                from .people import ensure_person
                ensure_person(conn, key.address, display_name)
                conn.execute(insert(schema.custodial_key).values(address=key.address, master_key_version=sealed.master_key_version, nonce=sealed.nonce, ciphertext=sealed.ciphertext))
                conn.execute(insert(links).values(issuer=provider.issuer, subject=subject, address=key.address, created_at=now))
        except IntegrityError:
            address = self.account(provider.issuer, subject)
            if address:
                return address
            raise
        return key.address
