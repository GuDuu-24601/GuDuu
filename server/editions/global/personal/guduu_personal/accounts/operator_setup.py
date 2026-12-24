# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The self-hosted node's setup page: the operator chooses the model provider here.

Only someone with a shell on the server can open it. `app.setup_link()` (run by the
installer, or later by the operator) prints a single-use link valid for 30 minutes.
Opening it exchanges the link for a one-hour, HttpOnly, SameSite=Strict session cookie
scoped to this page; the link itself stops working. Saving also requires the node's own
Origin. The page never shows the stored key. Its look and text are in operator_setup_page. Registered only on self-hosted nodes.
"""
import fcntl
import hashlib
import json
import os
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from flask import Blueprint, make_response, redirect, request

from guduu_personal.accounts import node_provider
from guduu_personal.accounts import operator_setup_page as view

PAGE = '/personal-ai/setup'
FEDERATION = PAGE + '/federation'
FEDERATION_MODES = ('off', 'allowlist', 'open')
START = PAGE + '/start/<token>'
COOKIE = 'guduu_setup'
FILE = 'operator-setup.json'
LINK_SECONDS = 30 * 60
SESSION_SECONDS = 60 * 60
HEADERS = {
    'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'",
    # A no-referrer policy makes browsers send `Origin: null` on the form's POST, which the
    # Origin check below would refuse. Same-origin still sends nothing to other sites.
    'Referrer-Policy': 'same-origin',
    'X-Frame-Options': 'DENY',
}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def state(root):
    file = Path(root) / FILE
    lock = os.open(Path(root) / (FILE + '.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            value = json.loads(file.read_text())
        except FileNotFoundError:
            value = {}
        now = time.time()
        value['sessions'] = {k: v for k, v in value.get('sessions', {}).items() if v > now}
        if value.get('link') and value['link']['expires'] <= now:
            value['link'] = None
        yield value
        temporary = file.with_name(FILE + '.new')
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, 'w') as handle:
            json.dump(value, handle)
        os.replace(temporary, file)
    finally:
        os.close(lock)


def create_link(root, origin):
    """A new single-use link; any earlier unused link stops working."""
    token = secrets.token_urlsafe(32)
    with state(root) as value:
        value['link'] = {'hash': digest(token), 'expires': time.time() + LINK_SECONDS}
    return origin + PAGE + '/start/' + token


def redeem(root, token):
    if not isinstance(token, str) or len(token) > 100:
        return None
    with state(root) as value:
        link = value.get('link')
        if not link or not secrets.compare_digest(link['hash'], digest(token)):
            return None
        value['link'] = None
        session = secrets.token_urlsafe(32)
        value['sessions'][digest(session)] = time.time() + SESSION_SECONDS
        return session


def signed_in(root):
    session = request.cookies.get(COOKIE)
    if not session or len(session) > 100:
        return False
    with state(root) as value:
        return digest(session) in value['sessions']


def language():
    return view.language(request.accept_languages)


def page(body, status=200):
    response = make_response(view.document(language(), body), status)
    response.headers.update(HEADERS)
    response.headers['Content-Type'] = 'text/html; charset=utf-8'
    return response


def federation_dir():
    value = os.environ.get('PERSONAL_FEDERATION_DIR')
    return Path(value) if value else None


def federation_status():
    """What the offline helper last applied, and whether a request is waiting for it.

    The page can only leave a request: the helper on the host validates and applies it,
    and Synapse restarts itself. Without the helper (IP installs) the switch is hidden."""
    folder = federation_dir()
    if folder is None:
        return None
    try:
        value = json.loads((folder / 'status.json').read_text())
    except (OSError, ValueError):
        return None
    if type(value) is not dict or value.get('version') != 1:
        return None
    value['pending'] = (folder / 'request.json').exists()
    return value


def server_lines(text):
    values = [line.strip() for line in (text or '').replace(',', '\n').splitlines() if line.strip()]
    if len(values) > 100 or any(len(value) > 255 for value in values):
        raise ValueError('INVALID_SERVERS')
    return values


def request_federation(body):
    folder = federation_dir()
    mode = body.get('mode')
    if folder is None or mode not in FEDERATION_MODES:
        raise ValueError('INVALID_SERVERS')
    value = {'mode': mode, 'servers': server_lines(body.get('servers')) if mode == 'allowlist' else [],
             'blocked': server_lines(body.get('blocked')) if mode != 'off' else []}
    temporary = folder / 'request.json.new'
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        json.dump(value, handle)
    os.replace(temporary, folder / 'request.json')


def form(host, notice='', error='', submitted=None, federation_notice='', federation_error=''):
    current = node_provider.summary(node_provider.load(host))
    return (view.form(language(), current, notice, error, submitted)
            + view.federation(language(), federation_status(), federation_notice, federation_error))


def denied():
    return page(view.denied(language()), 403)


def blueprint(host):
    routes = Blueprint('operator_setup', __name__)

    @routes.get(START)
    def start(token):
        session = redeem(host.ROOT, token)
        if not session:
            return denied()
        response = redirect(PAGE, code=303)
        response.set_cookie(COOKIE, session, max_age=SESSION_SECONDS, path=PAGE, secure=True,
                            httponly=True, samesite='Strict')
        response.headers.update(HEADERS)
        return response

    @routes.route(PAGE, methods=['GET', 'POST'])
    def settings():
        if not signed_in(host.ROOT):
            return denied()
        if request.method == 'GET':
            return page(form(host))
        if request.headers.get('Origin') != host.ORIGIN:
            return denied()
        t = view.TEXT[language()]
        submitted = {k: request.form.get(k, '') for k in ('provider', 'endpoint', 'model')}
        try:
            body = {'endpoint': view.endpoint_for(request.form), 'model': submitted['model'],
                    'key': request.form.get('key', '')}
            value = node_provider.validate(body, node_provider.load(host))
        except ValueError as error:
            message = t['errors'].get(str(error), t['errors']['INVALID_SETTINGS'])
            return page(form(host, error=message, submitted=submitted), 400)
        node_provider.store(host, value)
        return page(form(host, notice=t['saved']))

    @routes.post(FEDERATION)
    def federation():
        if not signed_in(host.ROOT) or request.headers.get('Origin') != host.ORIGIN:
            return denied()
        t = view.TEXT[language()]
        status = federation_status()
        if not status or not status.get('available'):
            return page(form(host), 409)
        try:
            request_federation(request.form)
        except ValueError:
            return page(form(host, federation_error=t['federation_errors']['INVALID_SERVERS']), 400)
        return page(form(host, federation_notice=t['federation_requested']))

    return routes


def allowed(path):
    return path in (PAGE, FEDERATION) or path.startswith(PAGE + '/start/')
