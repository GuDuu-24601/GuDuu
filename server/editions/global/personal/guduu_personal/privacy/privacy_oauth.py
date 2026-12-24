# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One synchronous, exact provider request per claimed OAuth callback operation."""
import base64
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlencode

_audit = logging.getLogger(__name__)
# Gunicorn configures its own loggers and can leave the root logger empty.
if not _audit.handlers:
    _audit.addHandler(logging.StreamHandler())
_audit.propagate = False
_audit.setLevel(logging.INFO)
_pending = ContextVar('claimed_oauth_request', default=None)
_ENDPOINTS = {
    'google': ('https://oauth2.googleapis.com/token', 'https://openidconnect.googleapis.com/v1/userinfo'),
    'x': ('https://api.x.com/2/oauth2/token', 'https://api.x.com/2/users/me'),
}


@contextmanager
def _permit(method, url, headers, data, *, json_body=False):
    if json_body:
        from guduu_personal.privacy.privacy_http import Request
        body = Request(method, url, json=data).content
    else:
        body = urlencode(data).encode('ascii') if data else b''
    state = _pending.set((method, url, headers, body, tuple(sorted(data))))
    try:
        yield
    finally:
        _pending.reset(state)


def exchange(call, provider, cfg, code, verifier):
    url = _ENDPOINTS[provider][0]
    if cfg['redirect_uri'] != 'https://app.guduu.co/personal-ai/' + provider + '/callback':
        raise ValueError('Invalid OAuth callback URI')
    data = dict(client_id=cfg['client_id'], redirect_uri=cfg['redirect_uri'],
                grant_type='authorization_code', code=code, code_verifier=verifier)
    headers = {'content-type': 'application/x-www-form-urlencoded'}
    if provider == 'google':
        data['client_secret'] = cfg['client_secret']
    else:
        credential = (cfg['client_id'] + ':' + cfg['client_secret']).encode()
        headers['authorization'] = 'Basic ' + base64.b64encode(credential).decode('ascii')
    with _permit('POST', url, headers, data):
        return call('POST', url, data=data)


def notion_exchange(call, cfg, code):
    """Use only after the owner-bound, single-use Notion callback has been claimed."""
    url = 'https://api.notion.com/v1/oauth/token'
    if cfg['redirect_uri'] != 'https://app.guduu.co/personal-ai/notion/callback':
        raise ValueError('Invalid OAuth callback URI')
    auth = base64.b64encode((cfg['client_id'] + ':' + cfg['client_secret']).encode()).decode('ascii')
    headers = {'authorization':'Basic ' + auth, 'content-type':'application/json','notion-version':'2026-03-11'}
    data = {'redirect_uri':cfg['redirect_uri'], 'grant_type':'authorization_code', 'code':code}
    with _permit('POST', url, headers, data, json_body=True):
        return call('POST', url, data=data)


def identity(call, provider, access_token):
    url = _ENDPOINTS[provider][1]
    with _permit('GET', url, {'authorization': 'Bearer ' + access_token}, {}):
        return call('GET', url, token=access_token)


def protected_request(request):
    expected = _pending.get()
    if expected is None:
        return None
    _pending.set(None)
    method, url, headers, body, fields = expected
    if (request.method != method or str(request.url) != url or request.content != body
            or any(request.headers.get_list(k) != [v] for k, v in headers.items())
            or set(request.extensions) - {'timeout'}):
        raise RuntimeError('LOCAL_PRIVACY_OAUTH_CHANGED')
    # Rebuild from the claimed operation, excluding cookies and caller-added headers.
    result = type(request)(method, url, headers=headers, content=body,
                           extensions=request.extensions)
    _audit.info('oauth_dispatch method=%s host=%s path=%s headers=%s fields=%s',
                                     method, result.url.host, result.url.path,
                                     ','.join(sorted(result.headers)), ','.join(fields))
    return result
