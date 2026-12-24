# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit server admission. Invitations never grant organization/channel roles."""
import hashlib
import secrets
from flask import abort, request, session
from sqlalchemy import MetaData, Table, Column, String, BigInteger, insert, select, update, inspect
from guduu_identity import is_account_address
from .settings import SettingsError

metadata = MetaData()
invitations = Table('identity_server_invitation', metadata,
    Column('digest', String(64), primary_key=True),
    Column('issuer', String(255), nullable=False),
    Column('subject', String(255), nullable=False),
    Column('creator', String(44), nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('state', String(16), nullable=False))


def configuration(value):
    if value is not None and (type(value) is not dict or set(value) != {'mode'} or value['mode'] not in ('public', 'invite')):
        raise SettingsError('server_access requires public or invite mode')
    return value


def install_schema(engine):
    metadata.create_all(engine)


class ServerAccess:
    def __init__(self, engine, mode):
        configuration({'mode': mode})
        if not inspect(engine).has_table(invitations.name):
            raise SettingsError('Install server admission schema explicitly')
        self.engine, self.mode = engine, mode

    def create(self, provider, subject, actor, now):
        if not is_account_address(subject) or not provider.allow_registration:
            raise ValueError('Invalid recipient or disabled registration')
        code = 'server_invitation_v1.' + secrets.token_urlsafe(32)
        with self.engine.begin() as conn:
            conn.execute(insert(invitations).values(digest=hashlib.sha256(code.encode()).hexdigest(),
                issuer=provider.issuer, subject=subject, creator=actor, expires_at=now + 86400, state='pending'))
        return code

    def admit(self, conn, provider, subject, code, now):
        if self.mode == 'public':
            return
        if not isinstance(code, str) or not code.startswith('server_invitation_v1.') or len(code) != 64:
            raise ValueError('Server invitation required')
        result = conn.execute(update(invitations).where(
            invitations.c.digest == hashlib.sha256(code.encode()).hexdigest(),
            invitations.c.issuer == provider.issuer, invitations.c.subject == subject,
            invitations.c.state == 'pending', invitations.c.expires_at > now,
        ).values(state='accepted'))
        if result.rowcount != 1:
            raise ValueError('Server invitation invalid')

    def mount_admin(self, app, operators, current_address, federation, federation_store, check_csrf, page, now, operator_check=None):
        def operator():
            address = current_address()
            permitted = operator_check(address) if operator_check else address in operators and not federation_store.is_external(address)
            if not permitted:
                abort(403)
            if type(session.get('auth_time')) is not int or not 0 <= now() - session['auth_time'] <= 300:
                abort(403)
            return address

        @app.route('/node-admin/server-invitations', methods=['GET', 'POST'])
        def server_invitations():
            actor = operator()
            code = None
            if request.method == 'POST':
                check_csrf()
                if request.form.get('action') == 'revoke':
                    with self.engine.begin() as conn:
                        conn.execute(update(invitations).where(invitations.c.digest == request.form.get('invitation'),
                            invitations.c.state == 'pending').values(state='revoked'))
                elif request.form.get('action') == 'create':
                    provider = federation.provider(request.form.get('provider'))
                    if not provider:
                        abort(400)
                    try:
                        code = self.create(provider, request.form.get('subject', ''), actor, now())
                    except ValueError:
                        abort(400)
                else:
                    abort(400)
            with self.engine.connect() as conn:
                rows = conn.execute(select(invitations).order_by(invitations.c.expires_at.desc()).limit(50)).mappings().all()
            rows = [dict(row, state='expired' if row['state'] == 'pending' and row['expires_at'] <= now() else row['state']) for row in rows]
            return page('server_invitations.html', access_mode=self.mode, invitation_code=code, invitations=rows)
