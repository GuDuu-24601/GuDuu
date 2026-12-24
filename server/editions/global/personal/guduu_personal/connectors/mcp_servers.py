# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Remote MCP servers the owner adds by URL: connect, test, list tools, remove.

Here only the fixed MCP handshake and tools/list leave the node; Main AI tool calls are in mcp_tools. Under required local
privacy each request is a prepared, approved, single-use gateway receipt bound to
the exact endpoint and body; the owner's explicit add/test request is the approval.
No conversation text, files or tool calls are sent here. The owner's key for an
endpoint stays in the encrypted account and is attached only as a header.
"""
import hashlib
import json
import re
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from guduu_personal.privacy import privacy_http as httpx

LIMIT = 10
PROTOCOL = '2025-06-18'
ACCEPTED_PROTOCOLS = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25')
HANDSHAKE = {
    'mcp.initialize': {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                       'params': {'protocolVersion': PROTOCOL, 'capabilities': {},
                                  'clientInfo': {'name': 'GuDuu', 'version': '1.0'}}},
    'mcp.initialized': {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
}
TOOL_NAME = re.compile(r'[A-Za-z0-9_.\-]{1,128}')
_pending = ContextVar('mcp_server_review', default=None)


class Unavailable(ValueError):
    pass


def listing(page, cursor):
    params = {'cursor': cursor} if cursor else {}
    return {'jsonrpc': '2.0', 'id': 2 + page, 'method': 'tools/list', 'params': params}


def endpoint(value):
    """A public HTTPS endpoint on port 443, without query, fragment or user info."""
    if type(value) is not str:
        raise Unavailable('MCP_ENDPOINT_INVALID')
    value = value.strip()
    parts = urlsplit(value)
    host = (parts.hostname or '').rstrip('.').lower()
    if (len(value) > 500 or not value.isascii() or any(ord(c) <= 32 or ord(c) == 127 or c == '\\' for c in value)
            or parts.scheme != 'https' or not host or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment or parts.port not in (None, 443)):
        raise Unavailable('MCP_ENDPOINT_INVALID')
    from guduu_personal.search import public_page_reader
    if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal')) or '.' not in host:
        raise Unavailable('MCP_ENDPOINT_PRIVATE')
    try:
        literal = public_page_reader.public_ip(host)
    except ValueError:
        literal = None
    if literal is False:
        raise Unavailable('MCP_ENDPOINT_PRIVATE')
    return 'https://' + host + (parts.path or '/')


def resolves_public(url):
    """Every address the name resolves to must be public. Checked right before connecting."""
    from guduu_personal.privacy import privacy_boundary
    public = privacy_boundary.resolves_public(urlsplit(url).hostname)
    if public is None:
        raise Unavailable('MCP_UNAVAILABLE')
    if not public:
        raise Unavailable('MCP_ENDPOINT_PRIVATE')


def label(value, fallback):
    if value is None or value == '':
        return fallback[:60]
    if type(value) is not str or not 1 <= len(value.strip()) <= 60 or any(ord(c) < 32 for c in value):
        raise Unavailable('MCP_LABEL_INVALID')
    return value.strip()


def key(value):
    if value is None or value == '':
        return ''
    if type(value) is not str or not 8 <= len(value) <= 512 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise Unavailable('MCP_KEY_INVALID')
    return value


def text(value, limit):
    if type(value) is not str:
        return ''
    return ' '.join(value.split())[:limit]


def tools_from(listings):
    seen, tools = set(), []
    for page in listings:
        rows = page.get('tools')
        if type(rows) is not list:
            raise Unavailable('MCP_PROTOCOL_ERROR')
        for row in rows:
            name = row.get('name') if isinstance(row, dict) else None
            if type(name) is not str or not TOOL_NAME.fullmatch(name) or name in seen:
                continue
            seen.add(name)
            hints = row.get('annotations') if isinstance(row.get('annotations'), dict) else {}
            tools.append(dict(name=name, title=text(row.get('title') or hints.get('title'), 120),
                              description=text(row.get('description'), 500),
                              read_only=hints.get('readOnlyHint') is True))
            if len(tools) >= 100:
                return tools
    return tools


def projection(account):
    """What the owner and Main AI may see. Keys are never projected."""
    rows = []
    for sid, row in sorted(account.get('mcp_servers', {}).items(), key=lambda kv: kv[1].get('added_at', 0)):
        rows.append(dict(id=sid, label=row['label'], endpoint=row['endpoint'], has_key=bool(row.get('key')),
                         auth='oauth' if row.get('oauth') else 'key' if row.get('key') else 'none',
                         state=row.get('state', 'failed'), error=row.get('error', ''),
                         checked_at=row.get('checked_at'), tools=row.get('tools', [])))
    return rows


def summary(account):
    """One Main AI catalog entry describing the owner's servers. Tool calls are not released."""
    rows = projection(account)
    parts = []
    for row in rows:
        names = [t['name'] for t in row['tools'][:12]]
        more = len(row['tools']) - len(names)
        parts.append('%s (%s, %s; %d tools%s%s)' % (
            row['label'], row['endpoint'], row['state'] + (' ' + row['error'] if row['error'] else ''), len(row['tools']),
            ': ' + ', '.join(names) if names else '', ' and %d more' % more if more > 0 else ''))
    purpose = ('Owner-added remote MCP servers, managed by the owner in Settings > MCP (add by HTTPS address, test, remove). '
               'Main AI calls their listed tools with mcp_call: tools the server marks read-only run directly, every other '
               'call waits for the owner to approve it on the paired device. Saved: '
               + ('; '.join(parts) if parts else 'none'))
    return dict(id='servers', name='Remote MCP servers', purpose=purpose, available=False, adapter=None,
                status='not_available', checked_at=None, tools=[])


# ---- reviewed transport -------------------------------------------------------------

@contextmanager
def reviewing(cards):
    token = _pending.set(cards)
    try:
        yield
    finally:
        _pending.reset(token)


def protect(request):
    """Release one request only if it matches an approved receipt, then spend it."""
    from guduu_personal.connectors import mcp_oauth
    signed_in = mcp_oauth.protect(request)
    if signed_in is not None:
        return signed_in
    cards = _pending.get()
    if cards is None:
        return None
    from guduu_personal.privacy import privacy_boundary
    try:
        body = json.loads(request.content)
    except ValueError:
        raise RuntimeError('MCP_REVIEW_REQUIRED') from None
    card = cards.get(hashlib.sha256(json.dumps([str(request.url), body], sort_keys=True).encode()).hexdigest())
    if (card is None or request.method != 'POST' or set(request.extensions) - {'timeout'}
            or len(request.content) > (9000 if card['envelope']['payload'].get('operation') == 'mcp.tools_call' else 4000)
            or str(request.url) != card['envelope']['target']):
        raise RuntimeError('MCP_REVIEW_REQUIRED')
    receipt = privacy_boundary.gateway('consume', card['envelope'])
    if receipt.get('id') != card['id'] or receipt.get('digest') != card['digest'] or receipt.get('payload') != card['envelope']['payload']:
        raise RuntimeError('MCP_REVIEW_REQUIRED')
    return request


def approve(scope, target, operation, body):
    from guduu_personal.privacy import privacy_boundary, privacy_tasks
    envelope = dict(schema='sovereign-egress-v1', scope=scope, target=target,
                    payload={'operation': operation, 'body': body})
    card = privacy_tasks.validate_card(privacy_boundary.gateway('prepare', envelope))
    if any(card[k] != envelope[k] for k in envelope):
        raise RuntimeError('MCP_REVIEW_REQUIRED')
    approval = {k: card[k] for k in ('id', 'schema', 'scope', 'digest')}
    if privacy_boundary.gateway('approve', dict(approval, reviewed=True)).get('approved') is not True:
        raise RuntimeError('MCP_REVIEW_REQUIRED')
    return {'id': card['id'], 'digest': card['digest'], 'envelope': envelope}


class Session:
    """One handshake plus listing against one endpoint, each request reviewed when required."""

    def __init__(self, client, url, secret, scope):
        self.client, self.url, self.scope = client, url, scope
        self.headers = {'Accept': 'application/json, text/event-stream', 'Content-Type': 'application/json'}
        if secret:
            self.headers['Authorization'] = 'Bearer ' + secret
        self.secret = secret

    def send(self, operation, body):
        from guduu_personal.privacy import privacy_boundary
        if privacy_boundary.required():
            card = approve(self.scope, self.url, operation, body)
            fingerprint = hashlib.sha256(json.dumps([self.url, body], sort_keys=True).encode()).hexdigest()
            with reviewing({fingerprint: card}):
                return self._post(body)
        return self._post(body)

    def _post(self, body):
        identity = body.get('id')
        with self.client.stream('POST', self.url, json=body, headers=dict(self.headers)) as response:
            if response.status_code in (401, 403):
                raise Unavailable('MCP_AUTH_REQUIRED')
            if response.status_code == 404 and identity is None:
                return None
            if response.status_code not in (200, 202, 204):
                raise Unavailable('MCP_UNAVAILABLE')
            session = response.headers.get('mcp-session-id')
            if session:
                if len(session) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in session):
                    raise Unavailable('MCP_PROTOCOL_ERROR')
                self.headers['Mcp-Session-Id'] = session
            if identity is None:
                return None
            raw, deadline = bytearray(), time.monotonic() + 20
            streaming = 'text/event-stream' in response.headers.get('content-type', '')
            for chunk in response.iter_bytes():
                if time.monotonic() > deadline:
                    raise Unavailable('MCP_TIMEOUT')
                raw.extend(chunk)
                if len(raw) > 262144:
                    raise Unavailable('MCP_RESULT_LIMIT')
                if streaming:
                    found = reply(raw, identity, final=False)
                    if found is not None:
                        return found
            return reply(raw, identity, final=True) if streaming else checked(json.loads(raw), identity)

    def probe(self):
        init = self.send('mcp.initialize', HANDSHAKE['mcp.initialize'])
        version = init.get('protocolVersion')
        if version not in ACCEPTED_PROTOCOLS:
            raise Unavailable('MCP_PROTOCOL_ERROR')
        self.headers['MCP-Protocol-Version'] = version
        self.send('mcp.initialized', HANDSHAKE['mcp.initialized'])
        pages, cursor = [], ''
        for page in range(3):
            result = self.send('mcp.tools_list', listing(page, cursor))
            pages.append(result)
            cursor = result.get('nextCursor') or ''
            if not cursor or type(cursor) is not str or len(cursor) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in cursor):
                break
        server = init.get('serverInfo') if isinstance(init.get('serverInfo'), dict) else {}
        return dict(name=text(server.get('name'), 60), tools=tools_from(pages))


def reply(raw, identity, *, final):
    blocks = bytes(raw).replace(b'\r\n', b'\n').split(b'\n\n')
    for block in (blocks if final else blocks[:-1]):
        data = b'\n'.join(line[5:].lstrip() for line in block.split(b'\n') if line.startswith(b'data:'))
        if not data:
            continue
        value = json.loads(data)
        if isinstance(value, dict) and type(value.get('id')) is type(identity) and value.get('id') == identity:
            return checked(value, identity)
    if final:
        raise Unavailable('MCP_PROTOCOL_ERROR')
    return None


def checked(value, identity):
    if (type(value) is not dict or value.get('jsonrpc') != '2.0' or type(value.get('id')) is not type(identity)
            or value.get('id') != identity or 'error' in value or type(value.get('result')) is not dict):
        raise Unavailable('MCP_PROTOCOL_ERROR')
    return value['result']


def probe(app, actor, sid, url, secret):
    resolves_public(url)
    scope = hashlib.sha256(json.dumps([str(app.ROOT), actor, 'mcp', sid, uuid.uuid4().hex]).encode()).hexdigest()
    with httpx.Client(timeout=httpx.Timeout(20, connect=8), trust_env=False, follow_redirects=False) as client:
        return Session(client, url, secret, scope).probe()


# ---- owner actions ------------------------------------------------------------------

FIELDS = {'mcp_add': {'label', 'endpoint', 'key', 'consent'}, 'mcp_test': {'server'}, 'mcp_remove': {'server'},
          'mcp_oauth_start': {'label', 'endpoint', 'consent'}, 'mcp_oauth_finish': {'state', 'code'}}


def handle(app, actor, body):
    from guduu_personal.catalog import launch_policy
    action = body.get('action')
    if action not in FIELDS or set(body) != {'action', 'revision'} | FIELDS[action]:
        raise app.Rejected('INVALID_REQUEST')
    if not launch_policy.allowed('connectors', 'mcp'):
        raise app.Rejected(launch_policy.ERROR, 409)
    with app.database() as c:
        account = app.account(c, actor)
        if account['revision'] != body['revision']:
            raise app.Rejected('CHANGED', 409)
        saved = dict(account.get('mcp_servers', {}))
        if action == 'mcp_oauth_finish':
            pending = account.get('mcp_oauth_pending')
            if (not pending or pending.get('claimed') or type(body['state']) is not str
                    or pending.get('state') != body['state'] or pending.get('expires', 0) < time.time()):
                raise app.Rejected('MCP_OAUTH_ATTEMPT_EXPIRED', 409)
            # Single use: the attempt is claimed before the code leaves the node.
            app.save(c, actor, dict(account, mcp_oauth_pending=dict(pending, claimed=True)))
    if action in ('mcp_oauth_start', 'mcp_oauth_finish'):
        return _oauth(app, actor, body, account, saved)
    try:
        if action == 'mcp_add':
            if body['consent'] is not True:
                raise app.Rejected('CONSENT_REQUIRED', 409)
            url = endpoint(body['endpoint'])
            if len(saved) >= LIMIT:
                raise app.Rejected('MCP_SERVER_LIMIT', 409)
            if any(row['endpoint'] == url for row in saved.values()):
                raise app.Rejected('MCP_SERVER_EXISTS', 409)
            secret, sid = key(body['key']), uuid.uuid4().hex[:16]
            name = label(body['label'], urlsplit(url).hostname)
        else:
            sid = body['server']
            if type(sid) is not str or sid not in saved:
                raise app.Rejected('MCP_SERVER_NOT_FOUND', 404)
            url, name = saved[sid]['endpoint'], saved[sid]['label']
            secret = saved[sid].get('key', '') if action != 'mcp_test' else None
    except Unavailable as exc:
        raise app.Rejected(str(exc), 400) from None
    row = None
    if action in ('mcp_add', 'mcp_test'):
        try:
            if secret is None:
                from guduu_personal.connectors import mcp_oauth
                secret = mcp_oauth.current_key(app, actor, sid, saved[sid])
            found = probe(app, actor, sid, url, secret)
            row = dict(state='connected', error='', tools=found['tools'])
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            if action == 'mcp_add':
                code = str(exc) if isinstance(exc, Unavailable) else (
                    'MCP_PRIVACY_REVIEW_UNAVAILABLE' if str(exc).startswith(('LOCAL_PRIVACY_', 'MCP_REVIEW')) else 'MCP_UNAVAILABLE')
                raise app.Rejected(code, 503) from None
            row = dict(state='failed', error=str(exc) if isinstance(exc, Unavailable) else 'MCP_UNAVAILABLE',
                       tools=saved[sid].get('tools', []))
    with app.database() as c:
        current = app.account(c, actor)
        if current['revision'] != body['revision'] or current.get('mcp_servers', {}) != account.get('mcp_servers', {}):
            raise app.Rejected('CHANGED', 409)
        servers = current.setdefault('mcp_servers', {})
        now = time.time()
        if action == 'mcp_remove':
            servers.pop(sid, None)
        elif action == 'mcp_add':
            servers[sid] = dict(label=name, endpoint=url, key=secret, added_at=now, checked_at=now,
                                consent=dict(at=now, endpoint=url), **row)
        else:
            servers[sid] = dict(servers[sid], checked_at=now, **row)
        current['mcp_revision'] = uuid.uuid4().hex
        current['revision'] = uuid.uuid4().hex
        app.save(c, actor, current)
        response = app.snapshot(c, actor)
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED', 401)
    return response


def _oauth(app, actor, body, account, saved):
    from guduu_personal.connectors import mcp_oauth
    if body['action'] == 'mcp_oauth_start':
        pending, url = mcp_oauth.start(app, actor, body, saved)
        with app.database() as c:
            current = app.account(c, actor)
            if current['revision'] != body['revision']:
                raise app.Rejected('CHANGED', 409)
            current['mcp_oauth_pending'] = pending
            app.save(c, actor, current)
            response = app.snapshot(c, actor)
        if app.identify() != actor:
            raise app.Rejected('LOGIN_REQUIRED', 401)
        response['mcp_authorization_url'] = url
        return response
    pending = account.get('mcp_oauth_pending')
    if not pending or pending.get('state') != body['state']:
        raise app.Rejected('MCP_OAUTH_ATTEMPT_EXPIRED', 409)
    sid, row = mcp_oauth.finish(app, actor, body, dict(pending, claimed=False))
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED', 401)
    with app.database() as c:
        current = app.account(c, actor)
        if (current.get('mcp_oauth_pending') or {}).get('state') != body['state']:
            raise app.Rejected('MCP_OAUTH_ATTEMPT_EXPIRED', 409)
        servers = current.setdefault('mcp_servers', {})
        if len(servers) >= LIMIT or any(r['endpoint'] == row['endpoint'] for r in servers.values()):
            raise app.Rejected('MCP_SERVER_EXISTS', 409)
        servers[sid] = row
        current.pop('mcp_oauth_pending', None)
        current['mcp_revision'] = uuid.uuid4().hex
        current['revision'] = uuid.uuid4().hex
        app.save(c, actor, current)
        return app.snapshot(c, actor)
