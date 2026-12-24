# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional operator control of pre-provisioned trust and immutable identity links.

Operators are explicitly named by deployment configuration. Remote identities also
require a pinned issuer, subject and provider fingerprint. Organization roles never
grant node privileges. Shared secrets and trust anchors remain file-injected.
"""
from dataclasses import replace
import secrets

from guduu_identity import is_account_address
from flask import url_for, abort, redirect, request, session, jsonify
from sqlalchemy import BigInteger, Boolean, Column, Integer, MetaData, String, Table, insert, select, update, inspect
from sqlalchemy.exc import IntegrityError

from .federation_store import links
from .settings import SettingsError

metadata = MetaData()
policies = Table('identity_trust_policy', metadata,
    Column('key', String(100), primary_key=True),
    Column('version', Integer, nullable=False),
    Column('enabled', Boolean, nullable=False),
    Column('registration', Boolean, nullable=False),
    Column('fingerprint', String(64), nullable=False))
audit = Table('identity_trust_audit', metadata,
    Column('id', String(64), primary_key=True),
    Column('actor', String(44), nullable=False),
    Column('target', String(100), nullable=False),
    Column('version', Integer, nullable=False),
    Column('enabled', Boolean, nullable=False),
    Column('created_at', BigInteger, nullable=False))


def install_schema(engine):
    metadata.create_all(engine)


class TrustManagement:
    def __init__(self, engine, base, operators, bindings=None, *, bootstrap=None):
        if (not operators and bootstrap is None) or (operators and bootstrap is not None) or len(operators) > 16 or any(not is_account_address(x) for x in operators):
            raise SettingsError('Trust operators must be explicitly configured local identity addresses')
        for table in metadata.tables.values():
            if not inspect(engine).has_table(table.name):
                raise SettingsError('Install optional trust management schema explicitly')
        self.engine, self.base, self._operators = engine, base, frozenset(operators)
        self.bootstrap = bootstrap
        self.reviewed_operators = None
        self.bindings = {}
        if bindings is not None:
            if not isinstance(bindings, dict) or set(bindings) - self.operators:
                raise SettingsError('Operator bindings must name explicitly configured operators')
            for address, value in bindings.items():
                if not isinstance(value, dict) or set(value) != {'provider','issuer','subject','fingerprint'}:
                    raise SettingsError('Exact operator source binding required')
                provider = base.provider(value['provider'])
                if (not provider or value['issuer'] != provider.issuer or value['fingerprint'] != provider.fingerprint
                        or not isinstance(value['subject'], str) or not 1 <= len(value['subject']) <= 255
                        or any(ord(c) < 32 for c in value['subject'])):
                    raise SettingsError('Operator binding does not match the provisioned source')
                self.bindings[address] = dict(value)

    @property
    def operators(self):
        if self.reviewed_operators is not None:
            return self.reviewed_operators.operators()
        return self.configured_operators()

    def configured_operators(self):
        address = self.bootstrap.address() if self.bootstrap else None
        return self._operators | (frozenset([address]) if address else frozenset())

    def can_operate(self, address, federation_store):
        if address not in self.operators:
            return False
        if not federation_store.is_external(address):
            return address not in self.bindings
        binding = self.bindings.get(address)
        if not binding or self.provider(binding['provider']) is None:
            return False
        provider = self.base.provider(binding['provider'])
        if provider is None or provider.fingerprint != binding['fingerprint']:
            return False
        with self.engine.connect() as conn:
            link = conn.execute(select(links).where(links.c.address == address)).mappings().first()
        return bool(link and link['issuer'] == binding['issuer'] and link['subject'] == binding['subject'])

    def policy(self, key):
        with self.engine.connect() as conn:
            return conn.execute(select(policies).where(policies.c.key == key)).mappings().first()

    def provider(self, key):
        candidate = self.base.provider(key)
        if candidate is None:
            return None
        policy = self.policy('provider:' + key)
        if policy is None:
            return candidate
        if not policy['enabled'] or policy['fingerprint'] != candidate.fingerprint:
            return None
        return replace(candidate, allow_registration=policy['registration'])

    @property
    def providers(self):
        return tuple(p for candidate in self.base.providers if (p := self.provider(candidate.id)))

    @property
    def clients(self):
        return self.base.clients

    def account_allowed(self, address):
        policy = self.policy('account:' + address)
        return policy is None or policy['enabled']

    def change(self, key, version, enabled, registration, fingerprint, actor, now, revocation=None, issuer=''):
        if type(version) is not int or version < 0 or type(enabled) is not bool or type(registration) is not bool:
            raise ValueError('Invalid policy')
        try:
            with self.engine.begin() as conn:
                values = dict(version=version + 1, enabled=enabled, registration=registration, fingerprint=fingerprint)
                if version == 0:
                    conn.execute(insert(policies).values(key=key, **values))
                elif conn.execute(update(policies).where(policies.c.key == key, policies.c.version == version).values(**values)).rowcount != 1:
                    raise ValueError('Policy changed; reload before editing')
                conn.execute(insert(audit).values(id=secrets.token_hex(24), actor=actor, target=key,
                                                 version=version + 1, enabled=enabled, created_at=now))
                if not enabled and revocation:
                    revocation.queue_trust_change(conn, issuer=issuer, address=key.removeprefix('account:') if key.startswith('account:') else '', actor=actor, now=now)
        except IntegrityError:
            raise ValueError('Policy changed; reload before editing') from None

    def mount(self, app, current_address, check_csrf, page, now, federation_store, session_revocation=None, node_monitor_directory=None, issuer=None):
        def require_operator():
            address = current_address()
            if not self.can_operate(address, federation_store):
                abort(403)
            if type(session.get('auth_time')) is not int or not 0 <= now() - session['auth_time'] <= 300:
                abort(403, description='Please sign in again before managing node trust')
            return address

        @app.get('/node-admin/trust')
        def trust_page():
            if current_address() is None:
                return redirect(url_for('login_form'), code=303)
            require_operator()
            rows = []
            for candidate in self.base.providers:
                policy = self.policy('provider:' + candidate.id)
                rows.append(dict(id=candidate.id, name=candidate.name, issuer=candidate.issuer,
                                 enabled=self.provider(candidate.id) is not None,
                                 registration=policy['registration'] if policy else candidate.allow_registration,
                                 version=policy['version'] if policy else 0,
                                 fingerprint=candidate.fingerprint))
            # Cursor rather than unbounded identity enumeration.
            cursor = request.args.get('after', '')
            if len(cursor) > 44:
                abort(400)
            with self.engine.connect() as conn:
                linked = conn.execute(select(links).where(links.c.address > cursor).order_by(links.c.address).limit(51)).mappings().all()
            accounts = []
            for link in linked[:50]:
                policy = self.policy('account:' + link['address'])
                accounts.append({**link, 'enabled': policy is None or policy['enabled'], 'version': policy['version'] if policy else 0})
            return page('node_trust.html', providers=rows, accounts=accounts, revocation_enabled=session_revocation is not None,
                        after=linked[49]['address'] if len(linked) > 50 else None)

        @app.get('/node-admin/handover-access')
        def handover_access():
            """Export only a recent, actual operator session check; no token or authority grant."""
            address = require_operator()
            from . import schema
            with self.engine.connect() as conn:
                identity = conn.execute(select(schema.account).where(
                    schema.account.c.address == address)).mappings().first()
            if not issuer or not identity or identity['kind'] != 'person' or identity['status'] != 'active':
                abort(403)
            response = jsonify(schema=1, issuer=issuer, subject=address,
                               role='node_trust_operator', verified_at=now())
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Content-Disposition'] = 'attachment; filename="node-admin-access.json"'
            return response

        @app.get('/node-admin/revocations')
        def revocations_page():
            require_operator()
            if session_revocation is None:
                abort(404)
            from .revocation_worker import worker_status
            from .node_monitor import operator_summary
            return page('node_revocations.html', progress=worker_status(self.engine, now()),
                        monitoring=operator_summary(node_monitor_directory, now()))

        @app.post('/node-admin/revocations/retry')
        def retry_revocation():
            actor = require_operator()
            check_csrf()
            if session_revocation is None or request.form.get('confirm') != 'retry':
                abort(400)
            from .revocation_worker import request_retry
            try:
                request_retry(self.engine, request.form.get('event', ''), request.form.get('kind', ''),
                    request.form.get('session', ''), int(request.form.get('version', '')), actor, now())
            except ValueError:
                abort(409)
            return redirect('/node-admin/revocations', code=303)

        @app.post('/node-admin/trust')
        def trust_change():
            actor = require_operator()
            check_csrf()
            kind, target = request.form.get('kind'), request.form.get('target', '')
            if kind == 'provider':
                candidate = self.base.provider(target)
                if candidate is None:
                    abort(404)
                fingerprint = candidate.fingerprint
                if request.form.get('fingerprint') != fingerprint:
                    abort(409)
            elif kind == 'account':
                if not federation_store.is_external(target):
                    abort(404)
                fingerprint = ''
            else:
                abort(400)
            if request.form.get('decision') not in ('enable', 'disable'):
                abort(400)
            binding = self.bindings.get(actor)
            if kind == 'account' and target in self.operators and request.form.get('decision') == 'disable':
                abort(409, description='Use the offline operator recovery process to change administrator access')
            if binding and kind == 'provider' and target == binding['provider'] and request.form.get('decision') == 'disable':
                abort(409, description='An operator cannot disable their own identity source')
            try:
                version = int(request.form.get('version', ''))
                self.change(kind + ':' + target, version, request.form['decision'] == 'enable',
                            request.form.get('registration') == 'on', fingerprint, actor, now(), session_revocation,
                            candidate.issuer if kind == 'provider' else '')
            except ValueError:
                abort(409)
            return redirect('/node-admin/trust', code=303)

        @app.post('/node-admin/disable-account')
        def disable_account():
            actor = require_operator()
            check_csrf()
            address = request.form.get('address', '')
            if not session_revocation or address in self.operators or request.form.get('confirm') != address:
                abort(400)
            from . import schema
            with self.engine.connect() as conn:
                account = conn.execute(select(schema.account).where(schema.account.c.address == address)).mappings().first()
            if not account or account['kind'] != 'person' or federation_store.is_external(address):
                abort(404)
            operation = session_revocation.revoke(address, now(), disabled=True, actor=actor)
            session['revocation_receipt'] = {'operation': operation, 'created_at': now()}
            return redirect('/logout-all/status', code=303)
