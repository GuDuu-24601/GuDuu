# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable cross-node revocation receipts. Delivery and downstream completion differ."""
import secrets
from urllib.parse import urlsplit

from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, insert, select, update, inspect
from sqlalchemy.exc import IntegrityError

from . import schema
from .federation_store import links
from .settings import SettingsError

metadata = MetaData()
watermarks = Table('identity_session_watermark', metadata,
    Column('address', String(44), primary_key=True), Column('cutoff', BigInteger, nullable=False))
inbox = Table('identity_revocation_inbox', metadata,
    Column('id', String(64), primary_key=True), Column('issuer', String(255), nullable=False),
    Column('subject', String(255), nullable=False), Column('cutoff', BigInteger, nullable=False),
    Column('disabled', Boolean, nullable=False), Column('address', String(44), nullable=True),
    Column('downstream', String(20), nullable=False))
outbox = Table('identity_revocation_outbox', metadata,
    Column('id', String(64), primary_key=True), Column('address', String(44), nullable=False),
    Column('destination', String(255), nullable=False), Column('cutoff', BigInteger, nullable=False),
    Column('disabled', Boolean, nullable=False), Column('state', String(20), nullable=False))

audit = Table('identity_revocation_audit', metadata,
    Column('operation', String(64), primary_key=True),
    Column('actor', String(44), nullable=False),
    Column('address', String(44), nullable=False),
    Column('disabled', Boolean, nullable=False),
    Column('created_at', BigInteger, nullable=False))

trust_jobs = Table('identity_trust_revocation_job', metadata,
    Column('id', String(64), primary_key=True), Column('issuer', String(255), nullable=False),
    Column('address', String(44), nullable=False), Column('cursor', String(44), nullable=False),
    Column('actor', String(44), nullable=False), Column('created_at', BigInteger, nullable=False),
    Column('state', String(20), nullable=False))

deliveries = Table('identity_revocation_delivery', metadata,
    Column('operation', String(64), primary_key=True), Column('event', String(64), primary_key=True))


def install_schema(engine):
    from . import revocation_worker  # noqa: F401  Registers the durable downstream intent tables.
    metadata.create_all(engine)


class SessionRevocation:
    def __init__(self, engine, settings, federation):
        from . import revocation_worker  # noqa: F401  Registers worker and operator recovery tables for the check below.
        inspector = inspect(engine)
        if any(not inspector.has_table(table.name) or not set(table.columns.keys()) <=
               {column['name'] for column in inspector.get_columns(table.name)} for table in metadata.tables.values()):
            raise SettingsError('Install optional session revocation schema explicitly')
        self.engine, self.settings, self.federation = engine, settings, federation

    def ready(self, address):
        with self.engine.connect() as conn:
            issuer = conn.execute(select(links.c.issuer).where(links.c.address == address)).scalar_one_or_none()
            if conn.execute(select(trust_jobs.c.id).where(trust_jobs.c.state == 'pending',
                (trust_jobs.c.address == address) | ((trust_jobs.c.address == '') & (trust_jobs.c.issuer == issuer))).limit(1)).first():
                return False
            return conn.execute(select(inbox.c.id).where(inbox.c.address == address,
                (inbox.c.downstream != 'completed') | (inbox.c.disabled == True)).limit(1)).first() is None

    def queue_trust_change(self, conn, *, issuer, address, actor, now):
        # The caller persists this in the same transaction as policy and audit.
        conn.execute(insert(trust_jobs).values(id=secrets.token_hex(24), issuer=issuer,
            address=address, cursor='', actor=actor, created_at=now, state='pending'))

    def expand_trust_jobs(self, now):
        with self.engine.begin() as conn:
            jobs = conn.execute(select(trust_jobs).where(trust_jobs.c.state == 'pending')
                .order_by(trust_jobs.c.created_at, trust_jobs.c.id).limit(1).with_for_update()).mappings().all()
            for job in jobs:
                query = select(links).where(links.c.address > job['cursor'])
                query = query.where(links.c.address == job['address']) if job['address'] else query.where(links.c.issuer == job['issuer'])
                rows = conn.execute(query.order_by(links.c.address).limit(20)).mappings().all()
                for row in rows:
                    self._invalidate(conn, row['address'], now)
                    operation = secrets.token_hex(24)
                    conn.execute(insert(inbox).values(id=operation, issuer=self.settings.issuer,
                        subject=row['address'], address=row['address'], cutoff=now, disabled=False, downstream='pending'))
                    conn.execute(insert(audit).values(operation=operation, actor=job['actor'],
                        address=row['address'], disabled=False, created_at=now))
                conn.execute(update(trust_jobs).where(trust_jobs.c.id == job['id']).values(
                    cursor=rows[-1]['address'] if rows else job['cursor'], state='pending' if len(rows) == 20 else 'completed'))

    def allowed(self, address, auth_time):
        with self.engine.connect() as conn:
            cutoff = conn.execute(select(watermarks.c.cutoff).where(watermarks.c.address == address)).scalar_one_or_none()
        return cutoff is None or (type(auth_time) is int and auth_time > cutoff)

    @staticmethod
    def _invalidate(conn, address, cutoff):
        # Serialize with existing account writes, independently of optional rows.
        account = conn.execute(select(schema.account.c.address).where(schema.account.c.address == address).with_for_update()).scalar_one_or_none()
        if account is None:
            raise ValueError('Unknown account')
        prior = conn.execute(select(watermarks.c.cutoff).where(watermarks.c.address == address)).scalar_one_or_none()
        if prior is None:
            conn.execute(insert(watermarks).values(address=address, cutoff=cutoff))
        elif prior < cutoff:
            conn.execute(update(watermarks).where(watermarks.c.address == address).values(cutoff=cutoff))
        conn.execute(update(schema.oauth_code).where(schema.oauth_code.c.address == address,
                                                    schema.oauth_code.c.auth_time <= cutoff).values(used=True))
        conn.execute(update(schema.access_token).where(schema.access_token.c.address == address,
                                                       schema.access_token.c.issued_at <= cutoff).values(revoked=True))

    def source_allowed(self, issuer, subject, auth_time):
        with self.engine.connect() as conn:
            if type(auth_time) is not int:
                return False
            return conn.execute(select(inbox.c.id).where(inbox.c.issuer == issuer, inbox.c.subject == subject,
                (inbox.c.disabled == True) | (inbox.c.cutoff >= auth_time)).limit(1)).first() is None

    def revoke(self, address, now, *, disabled=False, actor=None):
        """Called only after local identity verification; external accounts cannot relay."""
        with self.engine.begin() as conn:
            if conn.execute(select(links.c.address).where(links.c.address == address)).first():
                raise ValueError('No transitive revocation')
            self._invalidate(conn, address, now)
            if disabled:
                conn.execute(update(schema.account).where(schema.account.c.address == address).values(status='disabled'))
            # Notify only destinations that were actually issued an authorization token.
            registered = {c.client_id: c for c in self.federation.clients}
            clients = conn.execute(select(schema.access_token.c.client_id).where(schema.access_token.c.address == address).distinct()).scalars()
            destinations = set()
            for client in clients:
                if client in registered:
                    uri = urlsplit(registered[client].redirect_uris[0])
                    destinations.add(f'{uri.scheme}://{uri.netloc}')
            operation = secrets.token_hex(24)
            conn.execute(insert(audit).values(operation=operation, actor=actor or address, address=address,
                disabled=disabled, created_at=now))
            # Local downstream sessions need independent confirmation too.
            conn.execute(insert(inbox).values(id=operation, issuer=self.settings.issuer, subject=address,
                cutoff=now, disabled=disabled, address=address, downstream='pending'))
            for destination in destinations:
                event_id = secrets.token_hex(24)
                conn.execute(insert(deliveries).values(operation=operation, event=event_id))
                conn.execute(insert(outbox).values(id=event_id, address=address, destination=destination,
                    cutoff=now, disabled=disabled, state='pending'))
        return operation

    def receipt(self, operation):
        from sqlalchemy import func
        with self.engine.connect() as conn:
            local = conn.execute(select(inbox.c.downstream).where(inbox.c.id == operation)).scalar_one_or_none()
            if local is None:
                return None
            counts = dict(conn.execute(select(outbox.c.state, func.count()).join(deliveries,
                deliveries.c.event == outbox.c.id).where(deliveries.c.operation == operation)
                .group_by(outbox.c.state)).all())
        return dict(local=local, pending=counts.get('pending', 0), received=counts.get('received', 0),
            completed=counts.get('completed', 0), complete=local == 'completed' and not counts.get('pending') and not counts.get('received'))

    def signed(self, event, now):
        return jwt.encode({'alg': 'RS256', 'typ': 'guduu-revocation+jwt'},
            {'iss': self.settings.issuer, 'aud': event['destination'], 'sub': event['address'],
             'jti': event['id'], 'iat': now, 'exp': now + 300, 'cutoff': event['cutoff'], 'disabled': event['disabled']},
            RSAKey.import_key(self.settings.signing_key))

    def receive(self, encoded, provider, now):
        if not isinstance(encoded, str) or not 1 <= len(encoded) <= 8192:
            raise ValueError('Invalid revocation')
        token = jwt.decode(encoded, RSAKey.import_key(provider.public_key), algorithms=['RS256'])
        c = token.claims
        if (token.header.get('typ') != 'guduu-revocation+jwt' or
                any(k in token.header for k in ('jku', 'jwk', 'x5u', 'crit')) or
                c.get('iss') != provider.issuer or c.get('aud') != self.settings.issuer or
                any(type(c.get(k)) is not int for k in ('iat', 'exp', 'cutoff')) or
                not now - 300 <= c['iat'] <= now + 30 or not now < c['exp'] <= c['iat'] + 300 or
                not 0 <= c['cutoff'] <= c['iat'] or type(c.get('disabled')) is not bool or
                not isinstance(c.get('sub'), str) or not 1 <= len(c['sub']) <= 255 or
                not isinstance(c.get('jti'), str) or len(c['jti']) != 48 or
                any(char not in '0123456789abcdef' for char in c['jti'])):
            raise ValueError('Invalid revocation claims')
        try:
            with self.engine.begin() as conn:
                prior = conn.execute(select(inbox).where(inbox.c.id == c['jti'])).mappings().first()
                if prior:
                    if any(prior[k] != c[v] for k, v in [('issuer','iss'), ('subject','sub'), ('cutoff','cutoff'), ('disabled','disabled')]):
                        raise ValueError('Revocation ID conflict')
                    return prior['downstream']
                address = conn.execute(select(links.c.address).where(links.c.issuer == provider.issuer, links.c.subject == c['sub'])).scalar_one_or_none()
                if address:
                    # Target-local clocks are used to invalidate its local sessions.
                    self._invalidate(conn, address, now)
                state = 'pending' if address else 'not_linked'
                conn.execute(insert(inbox).values(id=c['jti'], issuer=provider.issuer, subject=c['sub'],
                    cutoff=c['cutoff'], disabled=c['disabled'], address=address, downstream=state))
                return state
        except IntegrityError:
            # Caller may retry the exact signed event; no downstream action ran here.
            raise ValueError('Concurrent revocation; retry') from None
