# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""OAuth sign-in for owner-added remote MCP servers (MCP authorization 2025-06-18).

The server names its authorization server in protected resource metadata (RFC 9728); its
metadata (RFC 8414) gives the endpoints. GuDuu registers itself as a public client (RFC 7591)
and uses PKCE (S256) with the resource indicator. The owner signs in in the system browser;
the fixed callback returns the code to the app, which finishes with its authenticated session.

Every request is to a public HTTPS host and, under local privacy, needs a gateway receipt for
a credential-free summary. The node attaches the code, verifier or refresh token itself and
the request is checked byte for byte against what was reviewed. Tokens stay in the encrypted
account and are never projected.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from contextvars import ContextVar
from urllib.parse import urlencode, urlsplit

from guduu_personal.connectors import mcp_servers
from guduu_personal.privacy import privacy_http as httpx

CALLBACK = 'https://app.guduu.co/personal-ai/mcp/callback'
RETURN = 'co.guduu.mobile://mcp-connector'
REGISTRATION = {'client_name': 'GuDuu', 'redirect_uris': [CALLBACK],
                'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
                'token_endpoint_auth_method': 'none'}
PENDING_SECONDS = 600
RESPONSE_LIMIT = 65536
_wire = ContextVar('mcp_oauth_wire', default=None)

Unavailable = mcp_servers.Unavailable


def _public(url):
    """A public HTTPS endpoint without query or fragment, resolved to public addresses."""
    value = mcp_servers.endpoint(url)
    mcp_servers.resolves_public(value)
    return value


def protect(request):
    """Release one OAuth request only if it is byte for byte the one prepared and reviewed."""
    wire = _wire.get()
    if wire is None:
        return None
    method, url, content, headers, card = wire
    if (request.method != method or str(request.url) != url or request.content != content
            or any(request.headers.get_list(k) != [v] for k, v in headers.items())
            or set(request.extensions) - {'timeout'}):
        raise RuntimeError('MCP_REVIEW_REQUIRED')
    _wire.set(None)
    if card is not None:
        from guduu_personal.privacy import privacy_boundary
        receipt = privacy_boundary.gateway('consume', card['envelope'])
        if receipt.get('id') != card['id'] or receipt.get('digest') != card['digest'] or receipt.get('payload') != card['envelope']['payload']:
            raise RuntimeError('MCP_REVIEW_REQUIRED')
    return type(request)(method, url, headers=headers, content=content, extensions=request.extensions)


def _send(client, scope, method, url, operation, reviewed, *, json_body=None, form=None):
    from guduu_personal.privacy import privacy_boundary
    headers = {'accept': 'application/json'}
    if form is not None:
        content = urlencode(form).encode('ascii')
        headers['content-type'] = 'application/x-www-form-urlencoded'
    elif json_body is not None:
        content = json.dumps(json_body, separators=(',', ':')).encode()
        headers['content-type'] = 'application/json'
    else:
        content = b''
    card = mcp_servers.approve(scope, url, operation, reviewed) if privacy_boundary.required() else None
    token = _wire.set((method, url, content, headers, card))
    try:
        response = client.request(method, url, content=content or None, headers=headers)
    finally:
        _wire.reset(token)
    if response.status_code not in (200, 201) or len(response.content) > RESPONSE_LIMIT:
        raise Unavailable('MCP_OAUTH_UNAVAILABLE' if operation != 'mcp.oauth_token' else 'MCP_OAUTH_TOKEN_REFUSED')
    try:
        value = response.json()
    except ValueError:
        raise Unavailable('MCP_OAUTH_UNAVAILABLE') from None
    if type(value) is not dict:
        raise Unavailable('MCP_OAUTH_UNAVAILABLE')
    return value


def _metadata(client, scope, urls):
    for url in urls:
        try:
            return url, _send(client, scope, 'GET', _public(url), 'mcp.oauth_metadata', {})
        except Unavailable:
            continue
    return None, None


def discover(client, scope, endpoint):
    """Authorization endpoints of the server at endpoint, or MCP_OAUTH_UNSUPPORTED."""
    parts = urlsplit(endpoint)
    origin, path = 'https://' + parts.hostname, parts.path.rstrip('/')
    candidates = ([origin + '/.well-known/oauth-protected-resource' + path] if path else []) + [origin + '/.well-known/oauth-protected-resource']
    _, resource = _metadata(client, scope, candidates)
    if not resource or type(resource.get('authorization_servers')) is not list or not resource['authorization_servers']:
        raise Unavailable('MCP_OAUTH_UNSUPPORTED')
    issuer = resource['authorization_servers'][0]
    if type(issuer) is not str:
        raise Unavailable('MCP_OAUTH_UNSUPPORTED')
    issuer = _public(issuer).rstrip('/') or issuer
    named = resource.get('resource')
    if named is not None and (type(named) is not str or urlsplit(named).hostname != parts.hostname):
        raise Unavailable('MCP_OAUTH_RESOURCE_MISMATCH')
    ip = urlsplit(issuer)
    iorigin, ipath = 'https://' + ip.hostname, ip.path.rstrip('/')
    _, meta = _metadata(client, scope, [iorigin + '/.well-known/oauth-authorization-server' + ipath,
                                        iorigin + '/.well-known/openid-configuration' + ipath,
                                        iorigin + ipath + '/.well-known/openid-configuration'])
    if not meta or str(meta.get('issuer', '')).rstrip('/') != issuer.rstrip('/'):
        raise Unavailable('MCP_OAUTH_UNSUPPORTED')
    if 'S256' not in (meta.get('code_challenge_methods_supported') or []):
        raise Unavailable('MCP_OAUTH_PKCE_UNSUPPORTED')
    if not meta.get('registration_endpoint'):
        raise Unavailable('MCP_OAUTH_REGISTRATION_UNSUPPORTED')
    found = {k: _public(meta[k]) if k != 'authorization_endpoint' else mcp_servers.endpoint(meta[k])
             for k in ('authorization_endpoint', 'token_endpoint', 'registration_endpoint')
             if type(meta.get(k)) is str}
    if len(found) != 3:
        raise Unavailable('MCP_OAUTH_UNSUPPORTED')
    scopes = resource.get('scopes_supported')
    scopes = [s for s in scopes if type(s) is str and re.fullmatch(r'[\x21\x23-\x5b\x5d-\x7e]{1,100}', s)][:20] if type(scopes) is list else []
    return dict(found, issuer=issuer, resource=endpoint, scopes=scopes)


def register(client, scope, meta):
    value = _send(client, scope, 'POST', meta['registration_endpoint'], 'mcp.oauth_register', REGISTRATION,
                  json_body=REGISTRATION)
    client_id = value.get('client_id')
    if type(client_id) is not str or not 1 <= len(client_id) <= 256 or any(ord(c) < 33 or ord(c) > 126 for c in client_id):
        raise Unavailable('MCP_OAUTH_REGISTRATION_FAILED')
    if value.get('token_endpoint_auth_method', 'none') != 'none':
        # A confidential client would need a secret on every token request; not supported.
        # A secret issued to a public client is never used or stored.
        raise Unavailable('MCP_OAUTH_CLIENT_UNSUPPORTED')
    return client_id


def tokens(value, previous=None):
    access = value.get('access_token')
    if type(access) is not str or not 8 <= len(access) <= 8192 or any(ord(c) < 33 or ord(c) > 126 for c in access):
        raise Unavailable('MCP_OAUTH_TOKEN_REFUSED')
    if str(value.get('token_type', 'bearer')).lower() != 'bearer':
        raise Unavailable('MCP_OAUTH_TOKEN_REFUSED')
    refresh = value.get('refresh_token', previous)
    if refresh is not None and (type(refresh) is not str or not 1 <= len(refresh) <= 8192):
        refresh = None
    expires = value.get('expires_in')
    expires = time.time() + (int(expires) if type(expires) in (int, float) and 30 <= expires <= 30 * 86400 else 3600)
    return access, refresh, expires


def exchange(client, scope, oauth, form_extra):
    reviewed = {'grant_type': form_extra['grant_type'], 'client_id': oauth['client_id'], 'resource': oauth['resource']}
    form = dict(form_extra, client_id=oauth['client_id'], resource=oauth['resource'])
    return _send(client, scope, 'POST', oauth['token_endpoint'], 'mcp.oauth_token', reviewed, form=form)


def _scope(app, actor, kind, ident):
    return hashlib.sha256(json.dumps([str(app.ROOT), actor, 'mcp-oauth', kind, ident, uuid.uuid4().hex]).encode()).hexdigest()


def _client():
    return httpx.Client(timeout=httpx.Timeout(20, connect=8), trust_env=False, follow_redirects=False)


def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')


# ---- owner actions ------------------------------------------------------------------

def start(app, actor, body, saved):
    """Discover, register and return the sign-in URL. Nothing is saved but the pending attempt."""
    if body['consent'] is not True:
        raise app.Rejected('CONSENT_REQUIRED', 409)
    try:
        url = mcp_servers.endpoint(body['endpoint'])
        name = mcp_servers.label(body['label'], urlsplit(url).hostname)
    except Unavailable as exc:
        raise app.Rejected(str(exc), 400) from None
    if len(saved) >= mcp_servers.LIMIT:
        raise app.Rejected('MCP_SERVER_LIMIT', 409)
    if any(row['endpoint'] == url for row in saved.values()):
        raise app.Rejected('MCP_SERVER_EXISTS', 409)
    try:
        mcp_servers.resolves_public(url)
        with _client() as client:
            scope = _scope(app, actor, 'start', url)
            meta = discover(client, scope, url)
            client_id = register(client, scope, meta)
    except (Unavailable, httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        code = str(exc) if isinstance(exc, Unavailable) else (
            'MCP_PRIVACY_REVIEW_UNAVAILABLE' if str(exc).startswith(('LOCAL_PRIVACY_', 'MCP_REVIEW')) else 'MCP_OAUTH_UNAVAILABLE')
        raise app.Rejected(code, 503) from None
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    pending = dict(state=state, verifier=verifier, expires=time.time() + PENDING_SECONDS, endpoint=url, label=name,
                   oauth=dict(client_id=client_id, issuer=meta['issuer'], token_endpoint=meta['token_endpoint'],
                              resource=url))
    query = dict(response_type='code', client_id=client_id, redirect_uri=CALLBACK, state=state,
                 code_challenge=challenge(verifier), code_challenge_method='S256', resource=url)
    if meta['scopes']:
        query['scope'] = ' '.join(meta['scopes'])
    return pending, meta['authorization_endpoint'] + '?' + urlencode(query)


def finish(app, actor, body, pending):
    """Exchange the code and list tools. Returns the server row to save (with tokens)."""
    if (type(body['state']) is not str or type(body['code']) is not str or not 1 <= len(body['code']) <= 4096
            or not pending or pending.get('expires', 0) < time.time() or pending.get('claimed')
            or not hmac.compare_digest(pending.get('state', ''), body['state'])):
        raise app.Rejected('MCP_OAUTH_ATTEMPT_EXPIRED', 409)
    oauth = pending['oauth']
    try:
        with _client() as client:
            value = exchange(client, _scope(app, actor, 'finish', pending['endpoint']), oauth,
                             dict(grant_type='authorization_code', code=body['code'], redirect_uri=CALLBACK,
                                  code_verifier=pending['verifier']))
        access, refresh, expires = tokens(value)
        sid = uuid.uuid4().hex[:16]
        found = mcp_servers.probe(app, actor, sid, pending['endpoint'], access)
    except (Unavailable, httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        code = str(exc) if isinstance(exc, Unavailable) else (
            'MCP_PRIVACY_REVIEW_UNAVAILABLE' if str(exc).startswith(('LOCAL_PRIVACY_', 'MCP_REVIEW')) else 'MCP_OAUTH_UNAVAILABLE')
        raise app.Rejected(code, 503) from None
    now = time.time()
    row = dict(label=pending['label'], endpoint=pending['endpoint'], key=access, added_at=now, checked_at=now,
               consent=dict(at=now, endpoint=pending['endpoint']), state='connected', error='', tools=found['tools'],
               oauth=dict(oauth, refresh_token=refresh, expires=expires))
    return sid, row


def callback(args):
    """Only the state and the code (or a cancellation) reach the fixed native callback."""
    state, code = args.get('state', ''), args.get('code', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', state):
        raise ValueError()
    if args.get('error'):
        return RETURN + '?' + urlencode({'state': state, 'error': 'cancelled'})
    if not 1 <= len(code) <= 4096:
        raise ValueError()
    return RETURN + '?' + urlencode({'state': state, 'code': code})


def current_key(app, actor, sid, row):
    """The bearer for a saved server, refreshing a signed-in server's token when it is about to expire."""
    oauth = row.get('oauth')
    if not oauth or oauth.get('expires', 0) > time.time() + 120:
        return row.get('key', '')
    if not oauth.get('refresh_token'):
        raise Unavailable('MCP_AUTH_REQUIRED')
    with _client() as client:
        value = exchange(client, _scope(app, actor, 'refresh', sid), oauth,
                         dict(grant_type='refresh_token', refresh_token=oauth['refresh_token']))
    access, refresh, expires = tokens(value, oauth['refresh_token'])
    with app.database() as c:
        account = app.account(c, actor)
        saved = account.get('mcp_servers', {}).get(sid)
        if not saved or saved.get('oauth', {}).get('refresh_token') != oauth['refresh_token']:
            raise Unavailable('MCP_AUTH_REQUIRED')
        saved['key'] = access
        saved['oauth'] = dict(saved['oauth'], refresh_token=refresh, expires=expires)
        app.save(c, actor, account)
    return access
