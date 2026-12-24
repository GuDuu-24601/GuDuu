# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-issued, email-bound admission for a private development node.

Admission is separate from authentication and from Matrix room federation.
Neither a room invitation nor a foreign identity grants this membership.
"""
import hashlib
import hmac
import json
import secrets
from flask import abort, request, session
from sqlalchemy import func, MetaData, Table, Column, String, BigInteger, Boolean, select, insert, update, inspect
from guduu_identity import normalize_email, is_account_address
from .service import IdentityError
from .settings import SettingsError, read_secret_file

metadata = MetaData()
invitations = Table('identity_test_invitation', metadata,
    Column('digest', String(64), primary_key=True), Column('email', String(254), nullable=False),
    Column('creator', String(44), nullable=False), Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False), Column('state', String(16), nullable=False),
    Column('accepted_address', String(44)))
members = Table('identity_test_member', metadata,
    Column('address', String(44), primary_key=True), Column('enabled', Boolean, nullable=False),
    Column('approved_by', String(44), nullable=False), Column('approved_at', BigInteger, nullable=False))


def install_schema(engine):
    metadata.create_all(engine)


def denied():
    return IdentityError('TEST_INVITATION_REQUIRED', 'testAccess.required', 403)


class TestAccess:
    def __init__(self, engine, owners, *, reusable_code_hash_path=None):
        if not isinstance(owners, list) or len(owners) != 1 or not is_account_address(owners[0]):
            raise SettingsError('Private test access requires one explicitly selected owner')
        if any(not inspect(engine).has_table(t.name) for t in metadata.tables.values()):
            raise SettingsError('Explicit test access schema installation required')
        from .store import IdentityStore
        from .federation_store import links
        owner = IdentityStore(engine).account_by_address(owners[0])
        with engine.connect() as conn:
            external = inspect(conn).has_table(links.name) and conn.execute(select(links.c.address).where(links.c.address == owners[0])).first()
        if not owner or owner.status != 'active' or not owner.email or external:
            raise SettingsError('Private test owner must be an active original local account')
        self.engine, self.owners = engine, frozenset(owners)
        self._reusable_hash = None
        if reusable_code_hash_path is not None:
            try:
                value = json.loads(read_secret_file(reusable_code_hash_path))
                if set(value) != {'salt', 'digest'}:
                    raise ValueError()
                salt, digest = bytes.fromhex(value['salt']), bytes.fromhex(value['digest'])
                if len(salt) != 32 or len(digest) != 32:
                    raise ValueError()
            except (TypeError, ValueError, KeyError):
                raise SettingsError('Invalid private reusable invitation hash file') from None
            self._reusable_hash = salt, digest

    @property
    def reusable_enabled(self):
        return self._reusable_hash is not None

    def limit_reusable_attempt(self, code, now):
        # Called before delivery and again before the account transaction.
        # Global persisted budget also bounds attempts across different IPs.
        if self.reusable_enabled and isinstance(code, str) and len(code) == 6:
            from .store import IdentityStore
            if IdentityStore(self.engine).hit_rate('private-test-reusable-invitation', 600, now) > 20:
                raise IdentityError('IDENTITY_RATE_LIMITED', '操作過於頻繁，請稍後再試', 429)

    def _matches_reusable(self, code):
        if not self._reusable_hash or not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
            return False
        salt, expected = self._reusable_hash
        actual = hashlib.scrypt(code.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)

    def check_before_send(self, email, account, code, now):
        """Validate admission without consuming an invitation or granting membership."""
        if account is not None and self.allowed(account.address):
            return
        self.limit_reusable_attempt(code, now)
        if self._matches_reusable(code):
            if account is not None:
                with self.engine.connect() as conn:
                    enabled = conn.scalar(select(members.c.enabled).where(
                        members.c.address == account.address))
                if enabled is False:
                    raise denied()
            return
        if not isinstance(code, str) or len(code) != 43:
            raise denied()
        digest = hashlib.sha256(code.encode()).hexdigest()
        with self.engine.connect() as conn:
            valid = conn.scalar(select(invitations.c.digest).where(
                invitations.c.digest == digest,
                invitations.c.email == normalize_email(email),
                invitations.c.state == 'pending', invitations.c.expires_at > now))
        if valid is None:
            raise denied()

    def preserve_existing(self, addresses, actor, now):
        """Explicit one-time import of the reviewed pre-cutover account snapshot.

        No account creation, activation, role change or identity-directory import.
        Fail closed on replay; callers must retain the reviewed snapshot privately.
        """
        from .schema import account
        if actor not in self.owners or not isinstance(addresses, list) or not addresses:
            raise denied()
        if len(set(addresses)) != len(addresses):
            raise ValueError('Duplicate snapshot entries')
        with self.engine.begin() as conn:
            if conn.scalar(select(func.count()).select_from(members)):
                raise ValueError('Existing admission snapshot already installed')
            found = set(conn.scalars(select(account.c.address).where(account.c.address.in_(addresses))))
            if found != set(addresses):
                raise ValueError('Snapshot contains unknown accounts')
            conn.execute(insert(members), [dict(address=address, enabled=True,
                approved_by=actor, approved_at=now) for address in addresses])

    def allowed(self, address):
        if address in self.owners:
            return True
        with self.engine.connect() as conn:
            return conn.scalar(select(members.c.enabled).where(members.c.address == address)) is True

    def create(self, email, actor, now):
        if actor not in self.owners:
            raise denied()
        email = normalize_email(email)
        code = secrets.token_urlsafe(32)
        with self.engine.begin() as conn:
            conn.execute(insert(invitations).values(digest=hashlib.sha256(code.encode()).hexdigest(),
                email=email, creator=actor, created_at=now, expires_at=now+86400, state='pending'))
        return code

    def consume(self, conn, email, code, address, now):
        if self._matches_reusable(code):
            existing = conn.execute(select(members).where(members.c.address == address)).first()
            if existing is not None:
                # A reusable code must not reactivate a revoked membership.
                if not existing.enabled:
                    raise denied()
                return
            conn.execute(insert(members).values(address=address, enabled=True,
                approved_by=next(iter(self.owners)), approved_at=now))
            return
        if not isinstance(code, str) or len(code) != 43:
            raise denied()
        digest = hashlib.sha256(code.encode()).hexdigest()
        result = conn.execute(update(invitations).where(invitations.c.digest == digest,
            invitations.c.email == normalize_email(email), invitations.c.state == 'pending',
            invitations.c.expires_at > now).values(state='accepted', accepted_address=address))
        if result.rowcount != 1:
            raise denied()
        creator = conn.scalar(select(invitations.c.creator).where(invitations.c.digest == digest))
        existing = conn.scalar(select(members.c.address).where(members.c.address == address))
        values = dict(enabled=True, approved_by=creator, approved_at=now)
        if existing:
            conn.execute(update(members).where(members.c.address == address).values(**values))
        else:
            conn.execute(insert(members).values(address=address, **values))

    def accept_existing(self, account, code, now):
        if self.allowed(account.address):
            return
        # Called only after verifying this exact mailbox's current OTP.
        with self.engine.begin() as conn:
            self.consume(conn, account.email, code, account.address, now)

    def mount(self, app, current_address, check_csrf, page, now):
        @app.route('/node-admin/test-access', methods=['GET', 'POST'])
        def test_access():
            actor = current_address()
            if actor not in self.owners:
                abort(403)
            if type(session.get('auth_time')) is not int or not 0 <= now()-session['auth_time'] <= 300:
                return page('test_access.html', 403, invitation_code=None, invitations=[], message='testAccess.reauthenticate')
            code = None
            if request.method == 'POST':
                check_csrf()
                action = request.form.get('action')
                if action == 'create':
                    try:
                        code = self.create(request.form.get('email', ''), actor, now())
                    except (ValueError, IdentityError):
                        return page('test_access.html', 400, invitation_code=None, invitations=[], message='testAccess.invalid')
                elif action == 'revoke':
                    with self.engine.begin() as conn:
                        conn.execute(update(invitations).where(invitations.c.digest == request.form.get('invitation'),
                            invitations.c.creator == actor, invitations.c.state == 'pending').values(state='revoked'))
                else:
                    abort(400)
            with self.engine.connect() as conn:
                rows=[dict(r) for r in conn.execute(select(invitations).order_by(invitations.c.created_at.desc()).limit(50)).mappings()]
            for row in rows:
                if row['state'] == 'pending' and row['expires_at'] <= now():
                    row['state'] = 'expired'
            return page('test_access.html', invitation_code=code, invitations=rows, reusable_enabled=self.reusable_enabled)
