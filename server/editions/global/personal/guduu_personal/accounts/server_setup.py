# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Server setup from the GuDuu App, for the administrator of a self-hosted node.

A self-hosted node is set up in the App after signing in,
not only on a web page. Becoming the administrator needs a setup code that only someone
with a shell on the server can print (`app.setup_code()`, shown by the installer): it
proves control of the machine, so the first account to sign in cannot take the node.
A new code replaces the administrator, which is how a lost account is recovered.

Requests carry the App's normal sign-in (Bearer). Only the bound account reads or
changes the model provider and federation; the stored key is never returned. The web
setup page (operator_setup) keeps working as the fallback. Registered only on
self-hosted nodes.
"""
import hmac
import secrets
import time

from flask import Blueprint, jsonify, request

from guduu_personal.accounts import node_provider, operator_setup

PATH = '/personal-ai/api/v1/server-setup'
CODE_SECONDS = 30 * 60
TRIES = 5
# No 0/O, 1/I/L: the code is read off a terminal and typed into the App.
ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
LENGTH = 10


def normalized(code):
    if not isinstance(code, str) or len(code) > 40:
        return None
    value = ''.join(c for c in code.upper() if c not in ' -')
    if len(value) != LENGTH or any(c not in ALPHABET for c in value):
        return None
    return value


def create_code(root):
    """A new single-use code; any earlier unused code stops working."""
    code = ''.join(secrets.choice(ALPHABET) for _ in range(LENGTH))
    with operator_setup.state(root) as value:
        value['code'] = {'hash': operator_setup.digest(code), 'expires': time.time() + CODE_SECONDS, 'tries': 0}
    return code[:5] + '-' + code[5:]


def claim(root, actor, code):
    """Bind this account as the administrator. False for a wrong, used or expired code."""
    clean = normalized(code)
    with operator_setup.state(root) as value:
        stored = value.get('code')
        if not stored or stored['expires'] <= time.time():
            value['code'] = None
            return False
        if clean is None or not hmac.compare_digest(stored['hash'], operator_setup.digest(clean)):
            stored['tries'] = stored.get('tries', 0) + 1
            if stored['tries'] >= TRIES:
                value['code'] = None
            return False
        value['code'] = None
        value['administrator'] = actor
        return True


def administrator(root):
    with operator_setup.state(root) as value:
        return value.get('administrator')


def describe(host, actor):
    admin = administrator(host.ROOT)
    result = {'administrator': admin == actor, 'claimed': admin is not None}
    if admin == actor:
        result['provider'] = node_provider.summary(node_provider.load(host))
        result['presets'] = [{'id': i, 'name': n, 'endpoint': e} for i, n, e in node_provider.PRESETS]
        status = operator_setup.federation_status()
        result['federation'] = None if status is None else {
            k: status.get(k) for k in ('available', 'mode', 'servers', 'blocked', 'pending', 'error')}
    return result


def refuse(code, status):
    response = jsonify({'error': code})
    response.status_code = status
    return response


def blueprint(host):
    routes = Blueprint('server_setup', __name__)

    @routes.route(PATH, methods=['GET', 'POST'])
    def setup():
        # The App sends no Origin; a page on another site must not drive this API.
        if request.headers.get('Origin') not in (None, host.ORIGIN):
            return refuse('FORBIDDEN', 403)
        actor = host.identify()
        if request.method == 'GET':
            return jsonify(describe(host, actor))
        body = request.get_json(silent=True)
        if type(body) is not dict:
            return refuse('INVALID_REQUEST', 400)
        action = body.get('action')
        if action == 'claim':
            if not claim(host.ROOT, actor, body.get('code')):
                return refuse('INVALID_CODE', 403)
            return jsonify(describe(host, actor))
        if administrator(host.ROOT) != actor:
            return refuse('NOT_ADMINISTRATOR', 403)
        if action == 'provider':
            try:
                value = node_provider.validate(
                    {k: body.get(k, '') for k in ('endpoint', 'model', 'key')}, node_provider.load(host))
            except ValueError as error:
                return refuse(str(error), 400)
            node_provider.store(host, value)
            return jsonify(describe(host, actor))
        if action == 'federation':
            status = operator_setup.federation_status()
            if not status or not status.get('available'):
                return refuse('FEDERATION_UNAVAILABLE', 409)
            servers = body.get('servers', [])
            blocked = body.get('blocked', [])
            if type(servers) is not list or type(blocked) is not list or not all(
                    type(s) is str for s in servers + blocked):
                return refuse('INVALID_SERVERS', 400)
            try:
                operator_setup.request_federation(
                    {'mode': body.get('mode'), 'servers': '\n'.join(servers), 'blocked': '\n'.join(blocked)})
            except ValueError:
                return refuse('INVALID_SERVERS', 400)
            return jsonify(describe(host, actor))
        return refuse('INVALID_REQUEST', 400)

    return routes
