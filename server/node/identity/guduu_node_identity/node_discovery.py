# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit, public Multi-Node metadata and exact-origin bearer API CORS.

Never fetch a user-supplied server URL or exchange a user's home credentials.
"""
import re
from urllib.parse import urlsplit
from flask import jsonify, request
from .settings import SettingsError


def origin(value):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r'[\s\\]', value):
        raise SettingsError('Invalid node origin')
    try:
        parsed = urlsplit(value)
        _ = parsed.port  # Accessing .port validates it: an invalid port raises ValueError here.
    except ValueError:
        raise SettingsError('Invalid node origin') from None
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ('', '/') or parsed.scheme not in ('https', 'http')
            or parsed.scheme == 'http' and parsed.hostname not in ('localhost', '127.0.0.1', '::1')):
        raise SettingsError('Invalid node origin')
    canonical = f'{parsed.scheme}://{parsed.netloc}'.rstrip('/')
    if value.rstrip('/') != canonical:
        raise SettingsError('Invalid node origin')
    return canonical


def validate(config):
    if config is None:
        return None
    required = {'version', 'node_id', 'name', 'origin', 'homeserver', 'authorization_origin', 'oauth_clients', 'capabilities'}
    if not isinstance(config, dict) or set(config) - {"applications", "identity_origin"} != required or type(config['version']) is not int or config['version'] != 1:
        raise SettingsError('Invalid node discovery configuration')
    for key in ('node_id', 'name'):
        value = config[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 80 or re.search(r'[\x00-\x1f\x7f]', value):
            raise SettingsError('Invalid node discovery name')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', config['node_id']):
        raise SettingsError('Invalid node ID')
    result = dict(config)
    for key in ('origin', 'homeserver', 'authorization_origin'):
        result[key] = origin(config[key])
    if result['homeserver'] != result['origin'] or result['authorization_origin'] != result['origin']:
        raise SettingsError('Multi-Node V1 requires a same-origin gateway')
    if 'identity_origin' in config:
        result['identity_origin'] = origin(config['identity_origin'])
    clients = config['oauth_clients']
    if not isinstance(clients, dict) or not 1 <= len(clients) <= 20:
        raise SettingsError('Explicit OAuth clients required')
    result['oauth_clients'] = {}
    for shell, client_id in clients.items():
        if origin(shell) != shell or not isinstance(client_id, str) or not re.fullmatch(r'[0-9A-HJKMNP-TV-Z]{26}', client_id):
            raise SettingsError('Invalid OAuth client registration')
        result['oauth_clients'][shell] = client_id
    capabilities = config['capabilities']
    if (not isinstance(capabilities, list) or not 1 <= len(capabilities) <= 32 or 'matrix' not in capabilities
            or any(not isinstance(c, str) or not re.fullmatch(r'[a-z][a-z0-9_.:-]{0,63}', c) for c in capabilities)):
        raise SettingsError('Invalid node capabilities')
    result['capabilities'] = list(dict.fromkeys(capabilities))
    if 'applications' in config:
        from .node_applications import validate_applications
        result['applications'] = validate_applications(config['applications'], result['capabilities'])
    return result


def mount(app, config, *, server_access=None, node_setup=None):
    metadata = validate(config)
    allowed = set(metadata['oauth_clients'])

    @app.get('/.well-known/guduu-node')
    def node_discovery():
        exposed = dict(metadata)
        if node_setup:exposed["name"]=node_setup.read()["name"]
        if server_access:
            exposed['server_access'] = {'mode': server_access.mode, 'version': 1}
        response = jsonify(exposed)
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.before_request
    def node_preflight():
        if not (request.path.startswith('/organizations/api/v1/') or
                request.path in {'/organizations/api/v2/collaboration/workspaces',
                                 '/organizations/api/v2/collaboration/members',
                                 '/organizations/api/v2/collaboration/chat',
                                 '/organizations/api/v2/collaboration/invitations',
                                 '/organizations/api/v2/collaboration/business',
                                 '/organizations/api/v2/collaboration/business/file',
                                 '/organizations/api/v2/collaboration/migration'}) or request.method != 'OPTIONS':
            return None
        headers = {h.strip().lower() for h in request.headers.get('Access-Control-Request-Headers', '').split(',') if h.strip()}
        if (request.headers.get('Origin') not in allowed
                or request.headers.get('Access-Control-Request-Method') not in {'GET', 'POST'}
                or not headers <= {'authorization', 'content-type', 'x-guduu-filename'}):
            return jsonify(error='FORBIDDEN'), 403
        return '', 204

    @app.after_request
    def node_cors(response):
        if (request.path.startswith('/organizations/api/v1/') or
                request.path in {'/organizations/api/v2/collaboration/workspaces',
                                 '/organizations/api/v2/collaboration/members',
                                 '/organizations/api/v2/collaboration/chat',
                                 '/organizations/api/v2/collaboration/invitations',
                                 '/organizations/api/v2/collaboration/business',
                                 '/organizations/api/v2/collaboration/business/file',
                                 '/organizations/api/v2/collaboration/migration'}) and request.headers.get('Origin') in allowed:
            response.headers['Access-Control-Allow-Origin'] = request.headers['Origin']
            response.headers['Access-Control-Allow-Methods'] = 'GET, POST'
            response.headers['Access-Control-Allow-Headers'] = 'Authorization, Content-Type, X-GuDuu-Filename'
            response.headers['Access-Control-Expose-Headers'] = 'Content-Disposition, Retry-After'
            response.vary.add('Origin')
        return response
