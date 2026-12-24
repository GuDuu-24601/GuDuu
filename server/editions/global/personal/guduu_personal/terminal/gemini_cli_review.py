# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One-request native review admission; never grants conversation-send authority."""
import hashlib
import hmac
import json
import time

SCHEMA = 'sovereign-egress-v1'


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def admit(host, actor, account, body, native, endpoint, actual_model):
    """Return a pending card or an exact admitted payload and device binding.

    The encrypted gateway owns the pending record and one-use consumption. All
    identity, project session, revision, target and native input bindings are part
    of its scope. A timeout is not permission to prepare or dispatch a replacement.
    """
    from guduu_personal.privacy import privacy_boundary
    from guduu_personal.privacy import privacy_pairing
    request = {'schema': SCHEMA,
               'scope': hashlib.sha256(canonical([
                   host.SERVER, actor, account['thread'], account['revision'],
                   body['terminal'], body['session'], actual_model, native]).encode()).hexdigest(),
               'target': endpoint + '/chat/completions',
               'payload': {'model': actual_model, 'native_gemini': True, 'request': native}}
    turn = request['scope'][:32]
    approval = body.get('review')
    if approval is None:
        card = privacy_boundary.gateway('prepare', request)
        if (card.get('scope') != request['scope'] or card.get('target') != request['target']
                or card.get('review_required') is not True or card.get('expires_at', 0) <= time.time()
                or card.get('digest') != hashlib.sha256(canonical(card.get('payload')).encode()).hexdigest()):
            raise host.Rejected('GEMINI_REVIEW_INVALID', 409)
        with host.database() as connection:
            card = privacy_pairing.review(host, connection, actor, account, turn, card)
        return {'status': 'privacy_paused', 'id': turn, 'thread': account['thread'],
                'revision': account['revision'], 'privacy_review': card}, None
    if type(approval) is not dict or set(approval) != {'id', 'digest', 'device_proof'}:
        raise host.Rejected('INVALID_REQUEST')
    device = None
    with host.database() as connection:
        current = host.account(connection, actor)
        if any(current[key] != account[key] for key in ('thread', 'revision', 'enabled')):
            raise host.Rejected('CHANGED', 409)
        if privacy_pairing.required():
            device = privacy_pairing.verify_review(host, connection, actor, {
                'thread': account['thread'], 'revision': account['revision'], 'id': turn,
                'review_id': approval['id'], 'digest': approval['digest'],
                'device_proof': approval['device_proof']})
    privacy_boundary.gateway('approve', {'schema': SCHEMA, 'scope': request['scope'],
        'id': approval['id'], 'digest': approval['digest'], 'reviewed': True})
    result = privacy_boundary.gateway('consume', request)
    payload = result.get('payload')
    if (result.get('id') != approval['id'] or type(payload) is not dict
            or set(payload) != {'model', 'native_gemini', 'request'}
            or payload['model'] != actual_model or payload['native_gemini'] is not True
            or result.get('digest') != approval['digest']
            or not hmac.compare_digest(hashlib.sha256(canonical(payload).encode()).hexdigest(), approval['digest'])):
        raise host.Rejected('GEMINI_REVIEW_CHANGED', 409)
    return None, (payload['request'], device)
