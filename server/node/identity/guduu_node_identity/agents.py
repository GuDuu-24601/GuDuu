# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicitly provisioned, human-controlled AI identities and host authentication.

No HTTP authentication claims or signing endpoint are provided here. The trusted
host obtains a proof from the AI key custodian, never the human's credentials.
"""
import json
import secrets
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import BigInteger, Boolean, Column, LargeBinary, MetaData, String, Table, insert, select, update, inspect, delete

from guduu_identity import CustodialKeyring, generate_account_key
from guduu_identity.address import address_from_public_key, is_account_address
from . import schema

metadata = MetaData()
agent = Table('identity_agent', metadata,
    Column('address', String(44), primary_key=True),
    Column('namespace', String(128), nullable=False),
    Column('controller', String(44), nullable=False),
    Column('public_key', LargeBinary(33), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False))
challenge = Table('identity_agent_challenge', metadata,
    Column('id', String(64), primary_key=True),
    Column('namespace', String(128), nullable=False),
    Column('agent', String(44), nullable=False),
    Column('controller', String(44), nullable=False),
    Column('context', String(2048), nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('consumed', Boolean, nullable=False))


class AgentError(RuntimeError):
    pass


def validate_schema(engine):
    inspector = inspect(engine)
    for table in metadata.sorted_tables:
        if not inspector.has_table(table.name) or not set(table.c.keys()) <= {
            column['name'] for column in inspector.get_columns(table.name)
        }:
            raise AgentError('AI_IDENTITY_SCHEMA_REQUIRED')


def install_schema(engine):
    metadata.create_all(engine)
    validate_schema(engine)


class AgentIdentities:
    def __init__(self, engine, *, namespace, issuer, keyring: CustodialKeyring, clock=time.time):
        validate_schema(engine)
        if not isinstance(namespace, str) or not namespace or len(namespace) > 128:
            raise AgentError('AI_IDENTITY_INVALID_SCOPE')
        self.engine, self.namespace, self.issuer = engine, namespace, issuer
        self.keyring, self.clock = keyring, clock

    def _person(self, conn, controller, *, lock=False):
        if not is_account_address(controller):
            raise AgentError('AI_IDENTITY_FORBIDDEN')
        where = (schema.account.c.address == controller, schema.account.c.kind == 'person',
                 schema.account.c.status == 'active', schema.account.c.issuer == self.issuer)
        if lock:
            if conn.execute(update(schema.account).where(*where).values(
                    status=schema.account.c.status)).rowcount != 1:
                raise AgentError('AI_IDENTITY_FORBIDDEN')
        elif not conn.execute(select(schema.account.c.address).where(*where)).first():
            raise AgentError('AI_IDENTITY_FORBIDDEN')

    def _owned(self, conn, controller, address):
        if not is_account_address(address):
            raise AgentError('AI_IDENTITY_FORBIDDEN')
        row = conn.execute(select(agent).join(schema.account, schema.account.c.address == agent.c.address).where(
            agent.c.namespace == self.namespace, agent.c.controller == controller, agent.c.address == address,
            agent.c.status == 'active', schema.account.c.status == 'active', schema.account.c.kind == 'ai',
            schema.account.c.issuer == self.issuer)).mappings().first()
        if row is None:
            raise AgentError('AI_IDENTITY_FORBIDDEN')
        return row

    @staticmethod
    def _public(row):
        return {key: row[key] for key in ('address', 'status', 'created_at')}

    def listing(self, controller):
        with self.engine.connect() as conn:
            self._person(conn, controller)
            rows = conn.execute(select(agent).where(agent.c.namespace == self.namespace,
                agent.c.controller == controller).order_by(agent.c.created_at.desc(), agent.c.address).limit(20)).mappings().all()
            return [self._public(row) for row in rows]

    def provision(self, controller):
        with self.engine.begin() as conn:
            self._person(conn, controller, lock=True)
            row = conn.execute(select(agent).where(agent.c.namespace == self.namespace,
                agent.c.controller == controller, agent.c.status == 'active')).mappings().first()
            if row is not None:
                self._owned(conn, controller, row['address'])
                return self._public(row)
            key = generate_account_key()
            sealed = self.keyring.seal(key)
            now = int(self.clock())
            conn.execute(insert(schema.account).values(address=key.address, kind='ai', custody='node',
                issuer=self.issuer, display_name='AI', status='active', created_at=now))
            conn.execute(insert(schema.custodial_key).values(address=key.address,
                master_key_version=sealed.master_key_version, nonce=sealed.nonce, ciphertext=sealed.ciphertext))
            conn.execute(insert(agent).values(address=key.address, namespace=self.namespace, controller=controller,
                public_key=key.public_key, status='active', created_at=now))
            conn.execute(insert(schema.event).values(kind='agent_create', subject=controller, ip_hash='',
                ok=True, detail=key.address, created_at=now))
            return {'address': key.address, 'status': 'active', 'created_at': now}

    def disable(self, controller, address):
        with self.engine.begin() as conn:
            self._person(conn, controller, lock=True)
            row = conn.execute(select(agent).where(agent.c.namespace == self.namespace,
                agent.c.controller == controller, agent.c.address == address)).mappings().first()
            if row is None:
                raise AgentError('AI_IDENTITY_FORBIDDEN')
            if row['status'] == 'disabled':
                return
            conn.execute(update(agent).where(agent.c.address == address).values(status='disabled'))
            conn.execute(update(schema.account).where(schema.account.c.address == address).values(status='disabled'))
            conn.execute(update(challenge).where(challenge.c.namespace == self.namespace,
                challenge.c.agent == address).values(consumed=True))
            conn.execute(insert(schema.event).values(kind='agent_disable', subject=controller, ip_hash='',
                ok=True, detail=address, created_at=int(self.clock())))

    def _context(self, controller, address, context):
        if (type(context) is not dict or set(context) != {'server_name', 'room_id', 'operation'} or
                any(type(value) is not str or not 1 <= len(value) <= 255 or
                    any(ord(char) < 32 for char in value) for value in context.values())):
            raise AgentError('AI_IDENTITY_INVALID_CONTEXT')
        return json.dumps({'protocol': 'guduu.agent.authentication.v1', 'namespace': self.namespace,
            'issuer': self.issuer, 'controller': controller, 'agent': address, **context},
            sort_keys=True, separators=(',', ':'), ensure_ascii=True)

    @staticmethod
    def _payload(identifier, context, expires_at):
        return json.dumps([identifier, context, expires_at], separators=(',', ':')).encode('utf-8')

    def issue(self, controller, address, context):
        encoded = self._context(controller, address, context)
        with self.engine.begin() as conn:
            self._person(conn, controller, lock=True)
            self._owned(conn, controller, address)
            now = int(self.clock())
            # Ephemeral challenges contain no permission receipt or audit history.
            conn.execute(delete(challenge).where(challenge.c.namespace == self.namespace,
                challenge.c.controller == controller, challenge.c.expires_at <= now))
            outstanding = conn.execute(select(challenge.c.id).where(challenge.c.namespace == self.namespace,
                challenge.c.controller == controller, challenge.c.consumed.is_(False))).all()
            if len(outstanding) >= 10:
                raise AgentError('AI_IDENTITY_CHALLENGE_LIMIT')
            identifier = secrets.token_hex(32)
            expires = now + 60
            conn.execute(insert(challenge).values(id=identifier, namespace=self.namespace, agent=address,
                controller=controller, context=encoded, expires_at=expires, consumed=False))
            return {'id': identifier, 'payload': self._payload(identifier, encoded, expires), 'expires_at': expires}

    def authenticate(self, controller, address, context, identifier, signature):
        encoded = self._context(controller, address, context)
        if type(identifier) is not str or len(identifier) != 64 or type(signature) is not bytes or not 8 <= len(signature) <= 80:
            raise AgentError('AI_IDENTITY_PROOF_INVALID')
        with self.engine.begin() as conn:
            self._person(conn, controller, lock=True)
            identity = self._owned(conn, controller, address)
            match = (challenge.c.id == identifier, challenge.c.namespace == self.namespace,
                challenge.c.agent == address, challenge.c.controller == controller, challenge.c.context == encoded,
                challenge.c.consumed.is_(False), challenge.c.expires_at > int(self.clock()),
                challenge.c.expires_at <= int(self.clock()) + 60)
            row = conn.execute(select(challenge).where(*match)).mappings().first()
            if row is None:
                raise AgentError('AI_IDENTITY_PROOF_INVALID')
            try:
                public = bytes(identity['public_key'])
                if address_from_public_key(public) != address:
                    raise ValueError('Invalid key binding')
                ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), public).verify(
                    signature, self._payload(identifier, encoded, row['expires_at']), ec.ECDSA(hashes.SHA256()))
            except (ValueError, InvalidSignature):
                raise AgentError('AI_IDENTITY_PROOF_INVALID') from None
            if conn.execute(update(challenge).where(*match).values(consumed=True)).rowcount != 1:
                raise AgentError('AI_IDENTITY_PROOF_INVALID')
        return address
