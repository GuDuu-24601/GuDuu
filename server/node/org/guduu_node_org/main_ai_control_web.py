# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Same-origin Main AI control routes used by the native and web clients.

GET never calls a model or an external service. Every POST needs the node's
origin, a bearer token, ``consent: true`` and an exact field schema.
"""
from flask import jsonify, request
from .service import OrgError
from .workspace_task_review import _decode

ROOT = '/organizations/api/v1/workspace/'


def _bearer(service, origins, *, post_only=False):
    if request.headers.get('Origin') not in (origins if post_only else origins | {None}):
        raise OrgError('FORBIDDEN', 403)
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer ') or not auth[7:]:
        raise OrgError('LOGIN_REQUIRED', 401)
    if service is None:
        raise OrgError('DIALOGUE_UNAVAILABLE', 503)
    return auth[7:]


def _body(origins):
    if request.headers.get('Origin') not in origins or not request.is_json:
        raise OrgError('FORBIDDEN', 403)
    if request.args or request.content_length is None or request.content_length > 24000:
        raise OrgError('INVALID_REQUEST')
    try:
        data = _decode(request.get_data(as_text=True))
    except Exception:
        raise OrgError('INVALID_REQUEST') from None
    if type(data) is not dict or data.get('consent') is not True:
        raise OrgError('INVALID_REQUEST')
    return data


def _fields(data, required, optional=()):
    if not set(required) <= set(data) or set(data) - set(required) - set(optional):
        raise OrgError('INVALID_REQUEST')


def _scope_query():
    """``scope=system`` or ``room_id`` [+ ``channel``]; anything else is rejected."""
    keys = set(request.args)
    if any(len(request.args.getlist(k)) != 1 for k in keys):
        raise OrgError('INVALID_REQUEST')
    if keys == {'scope'} and request.args['scope'] == 'system':
        return None
    if keys in ({'room_id'}, {'room_id', 'channel'}):
        return request.args['room_id'], request.args.get('channel')
    raise OrgError('INVALID_REQUEST')


def _component(service, name, factory):
    value = getattr(service, name, None)
    if value is None:
        raise OrgError(factory, 503)
    return value


def _view(data, component, token):
    """Return the system or channel view the caller asked to refresh."""
    if data.get('view') == 'system':
        return dict(system=component.read_system(token))
    if data.get('view') not in (None, 'channel'):
        raise OrgError('INVALID_REQUEST')
    return dict(channel=component.read_channel(token, data['room_id'], data.get('channel')))


def register(bp, service, origins):
    @bp.route(ROOT + 'main-ai-authority', methods=['GET', 'POST'])
    def main_ai_authority():
        token = _bearer(service, origins)
        escalator = _component(service, 'escalations', 'AUTHORITY_UNAVAILABLE')
        if request.method == 'GET':
            scope = _scope_query()
            return jsonify(escalator.read_system(token) if scope is None else escalator.read_channel(token, *scope))
        data = _body(origins)
        action = data.get('action')
        base = {'room_id', 'action', 'consent'}
        if action == 'request':
            _fields(data, base | {'capability', 'request_kind', 'scope', 'reason'}, {'channel', 'proposed_action', 'view'})
            created = escalator.create(token, data['room_id'], channel=data.get('channel'), capability=data['capability'],
                                       request_kind=data['request_kind'], scope=data['scope'], reason=data['reason'],
                                       proposed_action=data.get('proposed_action', ''))
            return jsonify(escalation=created, **_view(data, escalator, token))
        if action == 'resolve':
            _fields(data, base | {'escalation_id', 'decision'}, {'channel', 'note', 'terminal_slot', 'result_summary', 'view'})
            resolved = escalator.resolve(token, data['room_id'], data['escalation_id'], data['decision'],
                                         channel=data.get('channel'), note=data.get('note', ''),
                                         terminal_slot=data.get('terminal_slot'),
                                         result_summary=data.get('result_summary', ''))
            return jsonify(escalation=resolved, **_view(data, escalator, token))
        if action == 'broker_execute':
            _fields(data, base | {'escalation_id'}, {'channel', 'params', 'view', 'confirmation'})
            broker = _component(service, 'broker', 'AUTHORITY_UNAVAILABLE')
            outcome = broker.execute(token, data['room_id'], data['escalation_id'], channel=data.get('channel'),
                                     params=data.get('params'), confirmation=data.get('confirmation'))
            return jsonify(**outcome, **_view(data, escalator, token))
        if action == 'revoke':
            _fields(data, base | {'capability'}, {'channel', 'view'})
            revoked = escalator.revoke_grant(token, data['room_id'], data['capability'], channel=data.get('channel'))
            return jsonify(grant=revoked, **_view(data, escalator, token))
        raise OrgError('INVALID_REQUEST')

    @bp.route(ROOT + 'main-ai-supervisor', methods=['GET', 'POST'])
    def main_ai_supervisor():
        token = _bearer(service, origins)
        supervisor = _component(service, 'supervisor', 'SUPERVISOR_UNAVAILABLE')
        if request.method == 'GET':
            scope = _scope_query()
            return jsonify(supervisor.read_system(token) if scope is None else supervisor.read_channel(token, *scope))
        data = _body(origins)
        action = data.get('action')
        base = {'room_id', 'action', 'consent'}
        if action == 'watch_upsert':
            _fields(data, base | {'source_type', 'enabled', 'interval_seconds'}, {'channel', 'label', 'view'})
            watch = supervisor.upsert_watch(token, data['room_id'], channel=data.get('channel'),
                                            source_type=data['source_type'], enabled=data['enabled'],
                                            interval_seconds=data['interval_seconds'], label=data.get('label', ''))
            return jsonify(watch=watch, **_view(data, supervisor, token))
        if action == 'scan_now':
            # Without a room this scans every owned watch and returns the system view.
            _fields(data, {'action', 'consent'}, {'room_id', 'channel'})
            if 'channel' in data and 'room_id' not in data:
                raise OrgError('INVALID_REQUEST')
            return jsonify(supervisor.scan_now(token, data.get('room_id'), channel=data.get('channel')))
        if action == 'ingest':
            _fields(data, base | {'category', 'priority', 'title', 'summary'},
                    {'channel', 'external_ref', 'recommended_action', 'source_label', 'view'})
            item = supervisor.ingest_signal(token, data['room_id'], channel=data.get('channel'),
                                            category=data['category'], priority=data['priority'], title=data['title'],
                                            summary=data['summary'], external_ref=data.get('external_ref', ''),
                                            recommended_action=data.get('recommended_action', ''),
                                            source_label=data.get('source_label', ''))
            return jsonify(item=item, **_view(data, supervisor, token))
        if action == 'item_action':
            _fields(data, base | {'item_id', 'item_action'}, {'channel', 'note', 'snooze_seconds', 'view'})
            item = supervisor.act_on_item(token, data['room_id'], data['item_id'], data['item_action'],
                                          channel=data.get('channel'), note=data.get('note', ''),
                                          snooze_seconds=data.get('snooze_seconds', 3600))
            return jsonify(item=item, **_view(data, supervisor, token))
        if action == 'policy_update':
            _fields(data, {'action', 'consent', 'policy'})
            policy = supervisor.update_policy(token, data['policy'])
            return jsonify(policy=policy, system=supervisor.read_system(token))
        raise OrgError('INVALID_REQUEST')

    @bp.route(ROOT + 'main-ai-connectors', methods=['GET', 'POST'])
    def main_ai_connectors():
        token = _bearer(service, origins)
        connectors = _component(service, 'connectors', 'CONNECTORS_UNAVAILABLE')
        if request.method == 'GET':
            if request.args:
                raise OrgError('INVALID_REQUEST')
            return jsonify(connectors.read_catalog(token))
        data = _body(origins)
        action = data.get('action')
        if action == 'connect':
            _fields(data, {'action', 'consent', 'connector_id', 'config', 'secret'}, {'verify_live'})
            return jsonify(catalog=connectors.connect(token, data['connector_id'], config=data['config'],
                                                      secret=data['secret'], verify_live=data.get('verify_live', False)))
        if action in ('test', 'disconnect'):
            _fields(data, {'action', 'consent', 'connector_id'})
            if not isinstance(data['connector_id'], str):
                raise OrgError('INVALID_REQUEST')
            if action == 'test':
                return jsonify(connectors.test_connection(token, data['connector_id']))
            return jsonify(catalog=connectors.disconnect(token, data['connector_id']))
        raise OrgError('INVALID_REQUEST')

    @bp.route(ROOT + 'main-ai-harness', methods=['POST'])
    def main_ai_harness():
        token = _bearer(service, origins, post_only=True)
        harness = _component(service, 'harness', 'DIALOGUE_UNAVAILABLE')
        data = _body(origins)
        _fields(data, {'intent', 'consent'}, {'confirmed', 'room_id', 'channel', 'params', 'confirmation'})
        return jsonify(harness.run(token, intent=data['intent'], confirmed=data.get('confirmed', False),
                                   room_id=data.get('room_id'), channel=data.get('channel'),
                                   params=data.get('params'), confirmation=data.get('confirmation')))
