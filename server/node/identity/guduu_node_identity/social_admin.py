# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional, narrowly scoped Cloud configuration channel (social-admin v1).

No browser session, user token, or local-operator impersonation crosses this API.
The deployment pins one platform key and one return URL; disabled by default.
"""
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from flask import abort, jsonify, redirect, request, session
from sqlalchemy import insert, delete
from sqlalchemy.exc import IntegrityError
from .social_login import transactions, digest, failure


@dataclass(frozen=True)
class PlatformSocialAdmin:
    key: bytes = field(repr=False)
    return_url: str

    def __post_init__(self):
        url = urlsplit(self.return_url)
        if len(self.key) != 32 or url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment or url.path != '/console/settings':
            raise ValueError('Invalid social administrator configuration')


def signature(key, issuer, path, timestamp, nonce, raw):
    message = '\n'.join(['guduu-social-admin-v1', issuer, 'POST', path, timestamp, nonce, hashlib.sha256(raw).hexdigest()])
    return hmac.new(key, message.encode(), hashlib.sha256).hexdigest()


def mount(app, social, authority, store, now, csrf_token):
    def public(provider):
        config = social.config(provider)
        fields = {k: config['data'].get(k, '') for k in ('client_id', 'team_id', 'key_id')} if config else {}
        return dict(provider=provider, version=config['version'] if config else 0,
                    enabled=bool(config and config['enabled']), tested=bool(config and config['tested']),
                    has_secret=bool(config and config['data'].get('secret')), fields=fields,
                    callback_url=social.settings.issuer+'/social/callback/'+provider)

    @app.post('/internal/social-admin/v1/<provider>/<action>')
    def platform_social_admin(provider, action):
        if provider not in social.adapter.names or action not in ('read', 'save', 'enable', 'disable', 'test'):
            abort(404)
        if request.headers.get('Origin') is not None or request.headers.get('Cookie') or not request.is_json:
            abort(403)
        raw = request.get_data()
        timestamp = request.headers.get('X-GuDuu-Social-Time', '')
        nonce = request.headers.get('X-GuDuu-Social-Nonce', '')
        supplied = request.headers.get('X-GuDuu-Social-Signature', '')
        if not re.fullmatch(r'[0-9]{1,12}', timestamp) or abs(now()-int(timestamp)) > 30 or not re.fullmatch(r'[a-f0-9]{32}', nonce):
            abort(403)
        expected = signature(authority.key, social.settings.issuer, request.path, timestamp, nonce, raw)
        if not hmac.compare_digest(expected, supplied): abort(403)
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get('actor'), str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', data['actor']):
            abort(400)
        actor = 'platform:'+data['actor']
        # A persistent nonce reservation survives restarts and rejects request replay.
        try:
            with social.engine.begin() as conn:
                conn.execute(delete(transactions).where(transactions.c.stage=='admin_request', transactions.c.expires_at<now()))
                ident = digest('platform-request:'+nonce)
                conn.execute(insert(transactions).values(digest=ident, provider=provider, version=0,
                    binding='', expires_at=now()+60, stage='admin_request', payload=social.seal('tx:'+ident, {})))
        except IntegrityError:
            abort(409)
        if action == 'read': return jsonify(public(provider))
        if type(data.get('version')) is not int or data['version'] < 0: abort(400)
        config = social.config(provider)
        if data['version'] != (config['version'] if config else 0): raise failure('social.changed', 409)
        if action == 'save':
            fields = data.get('fields')
            if not isinstance(fields, dict) or set(fields) != {'client_id', 'secret', 'team_id', 'key_id'} or any(not isinstance(v, str) or len(v)>8192 for v in fields.values()): abort(400)
            fields = {k:v.strip() for k,v in fields.items()}
            if not fields['secret'] and config: fields['secret'] = config['data']['secret']
            try:
                social.save(provider, data['version'], fields, actor, now(), store)
            except (ValueError, TypeError):
                raise failure('social.config_invalid') from None
        elif action in ('enable', 'disable'):
            social.enable(provider, data['version'], action == 'enable')
            store.record_event('social_policy', subject=actor, ok=True, detail=provider+':'+action, now=now())
        else:
            if not config: raise failure()
            ticket = secrets.token_urlsafe(32)
            ident = digest(ticket)
            with social.engine.begin() as conn:
                conn.execute(insert(transactions).values(digest=ident, provider=provider, version=config['version'],
                    binding=digest(ticket), expires_at=now()+90, stage='admin_ticket',
                    payload=social.seal('tx:'+ident, {'actor':actor})))
            return jsonify(url=social.settings.issuer+'/social/platform-test?ticket='+ticket)
        return jsonify(public(provider))

    @app.get('/social/platform-test')
    def platform_social_test():
        ticket = request.args.get('ticket', '')
        row, config, payload = social.claim(ticket, ticket, 'admin_ticket', 'admin_used', now())
        binding = secrets.token_urlsafe(32)
        marker = secrets.token_urlsafe(32)
        session['social_platform_test'] = marker
        _, url = social.begin(row['provider'], binding, dict(mode='test', actor=payload['actor'],
            csrf=digest(csrf_token()), platform_marker=marker, platform_return=authority.return_url), now())
        response = redirect(url, code=303)
        response.set_cookie('guduu_social_binding', binding, max_age=600, secure=True, httponly=True, samesite='None', path='/social')
        return response
