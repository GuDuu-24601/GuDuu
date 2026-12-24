# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Restricted MAS session revoker and durable peer delivery.

MAS API pinned to 1.25.1. An uncertain finish is only inspected on later runs.
No account deletion, user impersonation, message reads or automatic unlocking.
"""
# Use one canonical module instance for SQLAlchemy table registration under -m.
if __name__ == '__main__':
    from .revocation_worker import main
    main()
    raise SystemExit(0)

import logging
import base64
import http.client
import json
import re
import ssl
import secrets
import time
from urllib.parse import quote, urlencode, urlsplit

from sqlalchemy import BigInteger, Integer, Column, String, Table, insert, select, update, func

from .session_revocation import metadata, inbox, outbox, trust_jobs
from .settings import read_secret_file
from .node_discovery import origin as valid_origin

_log = logging.getLogger(__name__)

steps = Table('identity_revocation_step', metadata,
    Column('event', String(64), primary_key=True), Column('kind', String(32), primary_key=True),
    Column('session', String(26), primary_key=True), Column('user', String(26), nullable=False),
    Column('state', String(20), nullable=False))
queues = Table('identity_revocation_queue_cursor', metadata,
    Column('kind', String(16), primary_key=True), Column('after', String(64), nullable=False))

health = Table('identity_revocation_worker_health', metadata,
    Column('name', String(16), primary_key=True), Column('seen', BigInteger, nullable=False))
retries = Table('identity_revocation_retry', metadata,
    Column('event', String(64), primary_key=True), Column('kind', String(32), primary_key=True),
    Column('session', String(26), primary_key=True), Column('version', Integer, nullable=False))
retry_audit = Table('identity_revocation_retry_audit', metadata,
    Column('id', String(64), primary_key=True), Column('actor', String(44), nullable=False),
    Column('event', String(64), nullable=False), Column('kind', String(32), nullable=False),
    Column('session', String(26), nullable=False), Column('version', Integer, nullable=False),
    Column('created_at', BigInteger, nullable=False))


def request_retry(engine, event, kind, session_id, version, actor, now):
    if type(version) is not int or version < 0:
        raise ValueError('Invalid retry version')
    match = (steps.c.event == event) & (steps.c.kind == kind) & (steps.c.session == session_id)
    retry_match = (retries.c.event == event) & (retries.c.kind == kind) & (retries.c.session == session_id)
    with engine.begin() as conn:
        pending = conn.execute(select(inbox.c.downstream).where(inbox.c.id == event).with_for_update()).scalar_one_or_none()
        if pending != 'pending':
            raise ValueError('Request no longer pending')
        if conn.execute(update(steps).where(match, steps.c.state == 'uncertain').values(state='retry_requested')).rowcount != 1:
            raise ValueError('Step changed')
        prior = conn.execute(select(retries.c.version).where(retry_match)).scalar_one_or_none()
        if (prior or 0) != version:
            raise ValueError('Retry version changed')
        if prior is None:
            conn.execute(insert(retries).values(event=event, kind=kind, session=session_id, version=1))
        else:
            conn.execute(update(retries).where(retry_match).values(version=version + 1))
        conn.execute(insert(retry_audit).values(id=secrets.token_hex(24), actor=actor,
            event=event, kind=kind, session=session_id, version=version + 1, created_at=now))


def worker_status(engine, now):
    with engine.connect() as conn:
        seen = conn.execute(select(health.c.seen).where(health.c.name == 'worker')).scalar_one_or_none()
        trust = conn.execute(select(func.count()).select_from(trust_jobs).where(trust_jobs.c.state == 'pending')).scalar_one()
        local = conn.execute(select(func.count()).select_from(inbox).where(inbox.c.downstream == 'pending')).scalar_one()
        remote = conn.execute(select(func.count()).select_from(outbox).where(outbox.c.state != 'completed')).scalar_one()
        match = (steps.c.event == retries.c.event) & (steps.c.kind == retries.c.kind) & (steps.c.session == retries.c.session)
        rows = conn.execute(select(steps, func.coalesce(retries.c.version, 0).label('version'))
            .outerjoin(retries, match).join(inbox, inbox.c.id == steps.c.event)
            .where(inbox.c.downstream == 'pending', steps.c.state.in_(['uncertain', 'retry_requested']))
            .order_by(steps.c.event, steps.c.kind, steps.c.session).limit(51)).mappings().all()
    return dict(recent=seen is not None and 0 <= now - seen <= 60, local=local, remote=remote, trust=trust,
                steps=rows[:50], more=len(rows) > 50)

_ID = re.compile(r'^[0-9A-HJKMNP-TV-Z]{26}$')


def valid_mas_prefix(value):
    # Only reviewed layouts are supported; origins remain path-free.
    if value not in ('', '/auth'):
        raise ValueError('Invalid MAS path prefix')
    return value


class Transport:
    def __init__(self, origin, token_path=None, client_id=None, client_secret_path=None, path_prefix=""):
        self.path_prefix = valid_mas_prefix(path_prefix)
        self.origin = urlsplit(valid_origin(origin))
        self.token_path = token_path
        self.client_id, self.client_secret_path = client_id, client_secret_path
        self.cached_token, self.expires = None, 0

    def __call__(self, method, path, body=None):
        if method not in ('GET', 'POST') or not path.startswith('/') or path.startswith('//') or len(path) > 2048:
            raise ValueError('Invalid request')
        cls = http.client.HTTPSConnection if self.origin.scheme == 'https' else http.client.HTTPConnection
        options = {'timeout': 8}
        if self.origin.scheme == 'https':
            options['context'] = ssl.create_default_context()
        connection = cls(self.origin.hostname, self.origin.port, **options)
        headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
        if self.client_id:
            headers['Authorization'] = 'Bearer ' + self.access_token()
        if self.token_path:
            headers['Authorization'] = 'Bearer ' + read_secret_file(self.token_path).decode('ascii').strip()
        try:
            connection.request(method, self.path_prefix + path, json.dumps(body) if body is not None else None, headers)
            response = connection.getresponse()
            raw = response.read(262145)
            if len(raw) > 262144 or response.getheader('Content-Type', '').split(';')[0] != 'application/json':
                raise ValueError('Invalid response')
            return response.status, json.loads(raw)
        finally:
            connection.close()

    def access_token(self):
        if self.cached_token and time.monotonic() < self.expires:
            return self.cached_token
        secret = read_secret_file(self.client_secret_path).decode('ascii').strip()
        credentials = base64.b64encode((quote(self.client_id, safe='') + ':' + quote(secret, safe='')).encode()).decode()
        cls = http.client.HTTPSConnection if self.origin.scheme == 'https' else http.client.HTTPConnection
        connection = cls(self.origin.hostname, self.origin.port, timeout=8)
        try:
            connection.request('POST', self.path_prefix + '/oauth2/token', urlencode({'grant_type':'client_credentials', 'scope':'urn:mas:admin'}),
                {'Authorization':'Basic ' + credentials, 'Content-Type':'application/x-www-form-urlencoded'})
            response = connection.getresponse()
            raw = response.read(16385)
            if response.status != 200 or len(raw) > 16384:
                raise ValueError('Worker authorization unavailable')
            data = json.loads(raw)
            if (not isinstance(data.get('access_token'), str) or not 1 <= len(data['access_token']) <= 8192 or
                    data.get('token_type', '').lower() != 'bearer' or type(data.get('expires_in')) is not int or
                    data['expires_in'] <= 0 or 'urn:mas:admin' not in data.get('scope', '').split()):
                raise ValueError('Invalid worker authorization')
            self.cached_token = data['access_token']
            self.expires = time.monotonic() + max(0, min(data['expires_in'], 3600) - 30)
            return self.cached_token
        finally:
            connection.close()


def validate_worker_config(options):
    if not isinstance(options, dict) or (set(options) - {'path_prefix'}) not in ({'mas_origin', 'token_path'}, {'mas_origin', 'client_id', 'client_secret_path'}):
        raise ValueError('Configure a fixed MAS origin and owner-only worker authorization')
    valid_mas_prefix(options.get('path_prefix', ''))
    valid_origin(options['mas_origin'])
    path = options.get('token_path') or options.get('client_secret_path')
    secret = read_secret_file(path).decode('ascii').strip()
    if not 32 <= len(secret) <= 8192 or any(c.isspace() for c in secret):
        raise ValueError('Invalid worker authorization file')
    if 'client_id' in options and (not isinstance(options['client_id'], str) or not _ID.fullmatch(options['client_id'])):
        raise ValueError('Invalid worker client')
    return options


class MasRevoker:
    def __init__(self, engine, transport):
        self.engine, self.transport = engine, transport

    def _request(self, method, path):
        code, data = self.transport(method, path, {} if method == 'POST' else None)
        if code != 200 or not isinstance(data, dict):
            raise ValueError('Session service unavailable')
        return data

    @staticmethod
    def _owned(row, kind, user):
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not _ID.fullmatch(row['id']):
            raise ValueError('Invalid session identifier')
        attrs = row.get('attributes', {})
        if kind == 'personal-sessions':
            if user not in (attrs.get('owner_user_id'), attrs.get('actor_user_id')):
                raise ValueError('Wrong session owner')
        elif attrs.get('user_id') != user:
            raise ValueError('Wrong session owner')
        return attrs

    def finish(self, event):
        address = event['address']
        if not isinstance(address, str) or not re.fullmatch(r'guduu1[a-z0-9]{38}', address):
            raise ValueError('Invalid local identity')
        code, response = self.transport('GET', '/api/admin/v1/users/by-username/' + quote(address, safe=''), None)
        if code == 404 and response == {'errors':[{'title':'User with username ' + json.dumps(address) + ' not found'}]}:
            return True  # Verified MAS response: no local application account exists.
        if code != 200 or not isinstance(response, dict):
            raise ValueError('Session service unavailable')
        user = response['data']['id']
        if not _ID.fullmatch(user) or response['data']['attributes']['username'] != address:
            raise ValueError('Wrong downstream account')
        # End browser authorization first, then every issued client and personal session.
        for kind in ('user-sessions', 'oauth2-sessions', 'compat-sessions', 'personal-sessions'):
            filters = ('owner_user', 'actor_user') if kind == 'personal-sessions' else ('user',)
            for owner_filter in filters:
                path = '/api/admin/v1/' + kind + '?' + urlencode({f'filter[{owner_filter}]': user, 'filter[status]': 'active', 'page[first]': '100'})
                # Each completed batch disappears from the first active page. Never follow server-supplied URLs.
                for batch in range(10):
                    rows = self._request('GET', path).get('data')
                    if not isinstance(rows, list) or len(rows) > 100:
                        raise ValueError('Invalid session listing')
                    if not rows:
                        break
                    for row in rows:
                        self._owned(row, kind, user)
                        session_id = row['id']
                        base = '/api/admin/v1/' + kind + '/' + session_id
                        state_field = 'revoked_at' if kind == 'personal-sessions' else 'finished_at'
                        identity = (steps.c.event == event['id']) & (steps.c.kind == kind) & (steps.c.session == session_id)
                        with self.engine.begin() as conn:
                            prior = conn.execute(select(steps).where(identity)).mappings().first()
                            if prior is None:
                                conn.execute(insert(steps).values(event=event['id'], kind=kind, session=session_id, user=user, state='uncertain'))
                        send = prior is None
                        if prior is not None and prior['state'] == 'retry_requested':
                            # Explicit operator request: inspect the exact owner and session first.
                            check = self._request('GET', base)['data']
                            attrs = self._owned(check, kind, user)
                            if check['id'] != session_id:
                                raise ValueError('Wrong session')
                            with self.engine.begin() as conn:
                                claimed = conn.execute(update(steps).where(identity, steps.c.state == 'retry_requested')
                                    .values(state='completed' if attrs.get(state_field) else 'uncertain')).rowcount == 1
                            if not claimed:
                                return False
                            send = not attrs.get(state_field)
                        if send:
                            # Persist intent before touching MAS. Do not repeat an uncertain mutation.
                            try:
                                self._request('POST', base + ('/revoke' if kind == 'personal-sessions' else '/finish'))
                            except Exception as exc:
                                # Type only: upstream messages may carry identifiers. The readback below decides the state.
                                _log.warning('session revocation request failed; verifying by readback: %s', type(exc).__name__)
                        check = self._request('GET', base)['data']
                        attrs = self._owned(check, kind, user)
                        if check['id'] != session_id or not attrs.get(state_field):
                            return False
                        with self.engine.begin() as conn:
                            conn.execute(update(steps).where(identity).values(state='completed'))
                else:
                    return False
        return True


class RevocationWorker:
    def __init__(self, revocation, downstream, peer_transport=Transport, *, workspace_recovery=None):
        self.service, self.downstream, self.peer_transport = revocation, downstream, peer_transport
        self.workspace_recovery = workspace_recovery

    def _batch(self, table, pending, kind):
        # A failed first page must not starve later accounts or offline peers.
        with self.service.engine.begin() as conn:
            cursor = conn.execute(select(queues.c.after).where(queues.c.kind == kind).with_for_update()).scalar_one_or_none()
            if cursor is None:
                conn.execute(insert(queues).values(kind=kind, after=''))
                cursor = ''
            query = select(table).where(pending).order_by(table.c.id).limit(20)
            rows = conn.execute(query.where(table.c.id > cursor)).mappings().all()
            if not rows and cursor:
                rows = conn.execute(query).mappings().all()
            conn.execute(update(queues).where(queues.c.kind == kind).values(after=rows[-1]['id'] if rows else ''))
            return rows

    def run_once(self, now):
        started = time.monotonic()
        def pulse():
            seen = now + int(time.monotonic() - started)
            with self.service.engine.begin() as conn:
                if conn.execute(update(health).where(health.c.name == 'worker').values(seen=seen)).rowcount != 1:
                    conn.execute(insert(health).values(name='worker', seen=seen))
        pulse()
        self.service.expand_trust_jobs(now)
        local = self._batch(inbox, inbox.c.downstream == 'pending', 'local')
        remote = self._batch(outbox, outbox.c.state != 'completed', 'remote')
        for event in local:
            pulse()
            try:
                complete = self.downstream.finish(event)
            except Exception:
                complete = False
            if complete:
                with self.service.engine.begin() as conn:
                    conn.execute(update(inbox).where(inbox.c.id == event['id']).values(downstream='completed'))
        for event in remote:
            pulse()
            # The path/provider ID is derived only from a current operator registration.
            client = next((client for client in self.service.federation.clients
                if any(uri.startswith(event['destination'] + '/federation/callback/') for uri in client.redirect_uris)), None)
            if client is None:
                continue
            callback = next(uri for uri in client.redirect_uris if uri.startswith(event['destination'] + '/federation/callback/'))
            provider_id = urlsplit(callback).path.rsplit('/', 1)[-1]
            if not re.fullmatch(r'[a-z][a-z0-9-]{0,31}', provider_id):
                continue
            try:
                code, data = self.peer_transport(event['destination'])('POST', '/federation/revocations/' + provider_id,
                                                                    {'event': self.service.signed(event, now)})
                if code != 200 or data.get('state') not in ('completed', 'pending', 'not_linked'):
                    continue
                state = 'completed' if data['state'] in ('completed', 'not_linked') else 'received'
                with self.service.engine.begin() as conn:
                    conn.execute(update(outbox).where(outbox.c.id == event['id']).values(state=state))
            except Exception:
                continue

        if self.workspace_recovery is not None:
            self.workspace_recovery.run_once(now + int(time.monotonic() - started), heartbeat=pulse)


def main():
    import argparse
    import time
    from .serve import CONFIG_ENV, load_config, engine_from_config
    import os
    parser = argparse.ArgumentParser(description='Process persisted node session revocations')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--check', action='store_true', help='Exit nonzero for stale worker, pending work or uncertain operations')
    args = parser.parse_args()
    config = load_config(os.environ[CONFIG_ENV])
    options = validate_worker_config(config.get('revocation_worker'))
    if config.get('session_revocation') is not True:
        raise ValueError('Enable session_revocation and explicitly install its schema first')
    # The worker does not serve login or send mail; do not assemble the web edition.
    from .settings import IdentitySettings
    from .federation_config import load_federation
    from .session_revocation import SessionRevocation
    settings = IdentitySettings.from_files(**{key: config[key] for key in (
        'issuer','server_name','master_key_path','master_key_version','signing_key_path',
        'client_id','client_secret_path','redirect_uris')})
    service = SessionRevocation(engine_from_config(config), settings, load_federation(config.get('federation_config_path'), settings))
    from .collaboration_recovery_host import for_worker
    workspace_recovery = for_worker(config, settings, service)
    if args.check:
        status = worker_status(service.engine, int(time.time()))
        workspace_ok = True
        if workspace_recovery is not None:
            status['workspace'] = workspace_recovery.status(int(time.time()))
            report = status['workspace']
            workspace_ok = report['recent'] and report['scanned'] and not report['failures'] and not report['queued'] and not report['uncertain']
        print(json.dumps({k:v for k,v in status.items() if k != 'steps'}))
        raise SystemExit(0 if status['recent'] and not status['local'] and not status['remote'] and not status['trust'] and workspace_ok else 1)
    worker = RevocationWorker(service, MasRevoker(service.engine, Transport(**{('origin' if k == 'mas_origin' else k):v for k,v in options.items()})), workspace_recovery=workspace_recovery)
    while True:
        worker.run_once(int(time.time()))
        if args.once:
            return
        time.sleep(10)


if __name__ == '__main__':
    main()
