# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bind exact metadata reads on the approved goal to single-use gateway receipts."""
import base64
import hashlib
import json
from urllib.parse import parse_qsl
from contextlib import contextmanager
from contextvars import ContextVar

from guduu_personal.privacy import privacy_boundary
from guduu_personal.privacy import privacy_pairing
from guduu_personal.privacy import privacy_tasks

_pending = ContextVar('approved_goal_connector', default=None)
TARGETS = {'notion.search': 'https://api.notion.com/v1/search',
           'dropbox.list': 'https://api.dropboxapi.com/2/files/list_folder'}


REFRESH = {'notion': 'https://api.notion.com/v1/oauth/token',
           'dropbox': 'https://api.dropboxapi.com/oauth2/token'}


def payload(op):
    if op.get('inputs'):
        raise ValueError('GOAL_CONNECTOR_REVIEW_REQUIRED')
    if op['name'] == 'notion.search':
        body = {'query': op['arguments']['query'], 'page_size': 20,
                'filter': {'value': 'page', 'property': 'object'}}
    else:
        path = op['arguments']['path']
        body = {'path': '' if path == '/' else path, 'recursive': False, 'include_deleted': False, 'limit': 100}
    return {'operation': op['name'], 'body': body}


def prepare(app, c, actor, goal, steps, grant_id):
    reads = [s for s in steps if (s.get('operation') or {}).get('name') in TARGETS]
    if not reads or not privacy_boundary.required():
        return {}
    row = c.execute('SELECT document FROM turns WHERE actor=? AND thread=? AND id=?',
                    (actor, goal['thread'], goal.get('source_turn'))).fetchone()
    doc = app.unseal(actor, goal['source_turn'], row['document']) if row else {}
    device = doc.get('goal_source_device') or doc.get('privacy_device_approval')
    privacy_pairing.check_current(app, c, actor, device)
    cards = {}
    for step in reads:
        op = step['operation']
        scope = hashlib.sha256(json.dumps([str(app.ROOT), actor, grant_id, step['id']]).encode()).hexdigest()
        envelope = dict(schema='sovereign-egress-v1', scope=scope, target=TARGETS[op['name']], payload=payload(op))
        provider = op['name'].split('.')[0]
        renewal = dict(envelope, target=REFRESH[provider], payload={
            'operation': provider + '.refresh', 'body': {'grant_type': 'refresh_token'}})
        cards[step['id']] = {'read': approve(envelope), 'refresh': approve(renewal)}
    return {'connector_device': device, 'connector_cards': cards}


def approve(envelope):
    card = privacy_tasks.validate_card(privacy_boundary.gateway('prepare', envelope))
    if any(card[k] != envelope[k] for k in envelope):
        raise ValueError('GOAL_CONNECTOR_REVIEW_REQUIRED')
    approval = {k: card[k] for k in ('id', 'schema', 'scope', 'digest')}
    if privacy_boundary.gateway('approve', dict(approval, reviewed=True)).get('approved') is not True:
        raise ValueError('GOAL_CONNECTOR_REVIEW_REQUIRED')
    return dict(id=card['id'], digest=card['digest'], envelope=envelope)


def renewal_request(request, provider, connection):
    from guduu_personal.connectors import dropbox_connection
    from guduu_personal.connectors import notion_connection
    config = (notion_connection if provider == 'notion' else dropbox_connection).config()
    if not config or config['client_id'] != connection.get('client') or not connection.get('refresh_token'):
        raise ValueError('CAPABILITY_CHANGED')
    body = {'grant_type': 'refresh_token', 'refresh_token': connection['refresh_token']}
    if provider == 'notion':
        basic = base64.b64encode((config['client_id'] + ':' + config['client_secret']).encode()).decode()
        if json.loads(request.content) != body or request.headers.get_list('authorization') != ['Basic ' + basic]:
            raise ValueError('CAPABILITY_CHANGED')
        return type(request)('POST', REFRESH[provider], json=body, extensions=request.extensions,
                             headers={'authorization': 'Basic ' + basic, 'Notion-Version': '2026-03-11'})
    body.update(client_id=config['client_id'], client_secret=config['client_secret'])
    if sorted(parse_qsl(request.content.decode(), strict_parsing=True)) != sorted(body.items()):
        raise ValueError('CAPABILITY_CHANGED')
    return type(request)('POST', REFRESH[provider], data=body, extensions=request.extensions)


@contextmanager
def reading(app, work):
    token = _pending.set((app, work))
    try:
        yield
    finally:
        _pending.reset(token)


def protect(request):
    active = _pending.get()
    if active is None:
        return None
    app, work = active
    from guduu_personal.goals import goal_automation as flow
    op = work['data']['operation']
    if op['name'] not in TARGETS:
        return None
    # Tokens are attached only after checking the account and current connection generation.
    provider = op['name'].split('.')[0]
    def verify():
        with app.database() as c:
            host = flow.TransactionHost(app, c)
            if not flow.permitted(host, work):
                raise ValueError('APPROVAL_CHANGED')
            row, grant = flow.grant(host, c, work['actor'], work['goal'])
            run = c.execute('SELECT state FROM personal_goal_runs WHERE actor=? AND goal=? AND grant_id=? AND step=? AND id=?',
                            (work['actor'], work['goal'], row['id'], work['step'], work['id'])).fetchone()
            if not run or run['state'] != 'dispatching':
                raise ValueError('APPROVAL_CHANGED')
            privacy_pairing.check_current(host, c, work['actor'], grant.get('connector_device'))
            card = grant.get('connector_cards', {}).get(work['step'])
            account = host.account(c, work['actor'])
            connection = account.get(provider + '_connection') or {}
            if not card or flow.goal_operations.binding(host, work['actor'], op) != grant['bindings'][work['step']]:
                raise ValueError('CAPABILITY_CHANGED')
            return card, connection
    cards, connection = verify()
    refreshing = str(request.url) == REFRESH[provider]
    card = cards['refresh' if refreshing else 'read']
    envelope = card['envelope']
    if (request.method != 'POST' or str(request.url) != envelope['target'] or
            set(request.extensions) - {'timeout'} or len(request.content) > 32000):
        raise ValueError('GOAL_CONNECTOR_REVIEW_REQUIRED')
    if refreshing:
        final = renewal_request(request, provider, connection)
    else:
        expected = payload(op)
        if str(request.url) != TARGETS[op['name']] or envelope['payload'] != expected or json.loads(request.content) != expected['body']:
            raise ValueError('GOAL_CONNECTOR_REVIEW_REQUIRED')
        token = connection.get('access_token')
        if not token or request.headers.get_list('authorization') != ['Bearer ' + token]:
            raise ValueError('CAPABILITY_CHANGED')
        headers = {'authorization': 'Bearer ' + token}
        if provider == 'notion':
            headers['Notion-Version'] = '2026-03-11'
        final = type(request)('POST', envelope['target'], headers=headers, json=expected['body'], extensions=request.extensions)
    receipt = privacy_boundary.gateway('consume', envelope)
    if receipt.get('id') != card['id'] or receipt.get('digest') != card['digest'] or receipt.get('payload') != envelope['payload']:
        raise ValueError('GOAL_CONNECTOR_REVIEW_REQUIRED')
    if verify() != (cards, connection):
        raise ValueError('CAPABILITY_CHANGED')
    return final
