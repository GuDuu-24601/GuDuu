# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One authorized foreground inbox index. Only returned IDs may expand to metadata."""
import hashlib
import json
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from urllib.parse import urlencode

from guduu_personal.billing import task_budget
from guduu_personal.catalog import launch_policy
from guduu_personal.privacy import privacy_boundary as boundary
from guduu_personal.privacy import privacy_pairing, privacy_tasks

INBOX = 'https://gmail.googleapis.com/gmail/v1/users/me/messages'
REFRESH = 'https://oauth2.googleapis.com/token'
METADATA = {'format': 'metadata', 'metadataHeaders': ['From', 'Subject', 'Date']}
_active = ContextVar('connector_read_review', default=None)
_pending = ContextVar('connector_http_request', default=None)


def preflight(app, actor, turn, account, scope, *, retry=None):
    """Bind a narrow inbox request to the foreground turn before dispatch."""
    from guduu_personal.connectors import google_connection as google
    context = task_budget._context.get()
    owner = hashlib.sha256((str(app.ROOT) + '\0' + actor).encode()).hexdigest()
    if context and context[1:] == (actor, turn) and boundary._scope.get() is None:
        boundary.bind_actor(actor, app.ROOT)
    if (not context or context[1:] != (actor, turn) or task_budget.background_scope.get()
            or not privacy_pairing.required() or boundary._scope.get() != owner):
        raise RuntimeError('CONNECTOR_REVIEW_REQUIRED')
    if (scope.get('query') not in ('in:inbox', 'in:inbox is:unread')
            or type(scope.get('limit')) is not int or not 1 <= scope['limit'] <= 50):
        raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
    scope = dict(scope)
    grant = account['google_connection']
    generation = google.binding(account)
    if not generation or not google.projection(account)['gmail_readable']:
        raise RuntimeError('CONNECTOR_AUTH_CHANGED')
    key = hashlib.sha256(json.dumps(['connector-v1', owner, turn, generation, scope],
                                    sort_keys=True).encode()).hexdigest()
    approvals = {}
    operations = [('gmail.inbox', INBOX, dict(q=scope['query'], maxResults=scope['limit'], **METADATA))]
    if grant.get('expires', 0) <= time.time() + 120:
        operations.append(('google.refresh', REFRESH, {'grant_type': 'refresh_token'}))
    for name, target, body in operations:
        envelope = dict(schema='sovereign-egress-v1', target=target, scope=key,
                        payload=dict(operation=name, body=body))
        card = None
        if retry is not None and not retry.get('signed_source'):
            # Compatibility for a pending review or a task without a signed source.
            card = privacy_tasks.preflight_body(envelope, media=False)
            if card['payload'] != envelope['payload']:
                raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
        else:
            # Changing the query or limit must not open another slot on this turn.
            envelope['scope'] = task_budget.key('foreground-inbox-v1', [owner, turn, generation, name])
        approvals[target] = (envelope, card)
    return Inbox(app, actor, turn, generation, scope, approvals, retry)


class Inbox:
    def __init__(self, app, actor, turn, generation, scope, approvals, retry):
        self.app, self.actor, self.turn = app, actor, turn
        self.generation, self.scope, self.approvals = generation, scope, approvals
        self.retry = retry
        self.attempt = None
        self.remaining = None
        self.lock = Lock()

    def verify(self):
        from guduu_personal.connectors import google_connection as google
        if (not privacy_pairing.required() or not boundary.required()
                or not launch_policy.service_allowed('gmail')
                or (self.retry is not None and not launch_policy.allowed('actions', 'goal_read_resume'))):
            raise RuntimeError('CONNECTOR_REVIEW_REQUIRED')
        if self.retry is None:
            task_budget.ensure_dispatch()
        context = task_budget._context.get()
        if not context or context[1:] != (self.actor, self.turn) or task_budget.background_scope.get():
            raise RuntimeError('CONNECTOR_REVIEW_REQUIRED')
        with self.app.database() as c:
            account = self.app.account(c, self.actor)
            if self.retry is not None:
                # Explicit user recovery is a new, unmetered metadata operation.
                # It cannot reopen the settled source turn or reserve a model call.
                from guduu_personal.connectors import connector_retry
                from guduu_personal.goals import goal_automation
                retry = self.retry
                doc = connector_retry.source(self.app,c,self.actor,retry['turn'],retry['thread'])
                _, record = goal_automation.load(self.app,c,self.actor,retry['goal'])
                goal = (record or {}).get('goal') or {}
                task = goal.get('connection_task') or {}
                if (not privacy_pairing.required() or not self.attempt or not doc
                        or doc.get('connection_task_id') != retry['goal']
                        or goal.get('status') != 'active' or task.get('state') != 'reading'
                        or task.get('attempt') != self.attempt or task.get('source_turn') != retry['turn']
                        or account['thread'] != retry['thread']
                        or task_budget.account_fingerprint(account) != retry['account']):
                    raise RuntimeError('CONNECTOR_AUTH_CHANGED')
                if retry.get('signed_source') and doc.get('goal_source_device') != retry['device']:
                    raise RuntimeError('CONNECTOR_AUTH_CHANGED')
                privacy_pairing.check_current(self.app,c,self.actor,retry['device'])
            if (not account.get('enabled') or google.binding(account) != self.generation
                    or not google.projection(account)['gmail_readable']):
                raise RuntimeError('CONNECTOR_AUTH_CHANGED')
            return account['google_connection']

    def consume(self, target):
        pair = self.approvals.pop(target, None)
        if not pair:
            raise RuntimeError('CONNECTOR_REVIEW_REQUIRED')
        envelope, card = pair
        if card is None:
            receipt = boundary.gateway('connector-read', envelope)
            raw = json.dumps(envelope['payload'], ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()
            if (receipt.get('authority') != 'foreground_inbox' or not receipt.get('id')
                    or receipt.get('digest') != hashlib.sha256(raw).hexdigest()
                    or any(receipt.get(k) != v for k, v in envelope.items())):
                raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
            return
        receipt = boundary.gateway('consume', envelope)
        if (receipt.get('id') != card['id'] or receipt.get('digest') != card['digest']
                or receipt.get('payload') != envelope['payload']):
            raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')

    def dispatch(self, request):
        from guduu_personal.connectors import google_connection as google
        grant = self.verify()
        if set(request.extensions) - {'timeout'}:
            raise RuntimeError('LOCAL_PRIVACY_TRANSPORT_UNSUPPORTED')
        if str(request.url) == REFRESH:
            cfg = google.config()
            data = dict(client_id=cfg['client_id'], client_secret=cfg['client_secret'],
                        refresh_token=grant['refresh_token'], grant_type='refresh_token')
            if (request.method != 'POST' or request.content != urlencode(data).encode()
                    or request.headers.get_list('content-type') != ['application/x-www-form-urlencoded']):
                raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
            final = type(request)('POST', REFRESH, data=data, extensions=request.extensions)
            self.consume(REFRESH)
        else:
            auth = 'Bearer ' + grant['access_token']
            if (request.method != 'GET' or request.content or request.headers.get_list('authorization') != [auth]):
                raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
            url = str(request.url)
            if url == INBOX + '?' + urlencode(dict(q=self.scope['query'], maxResults=self.scope['limit'])):
                self.consume(INBOX)
            else:
                with self.lock:
                    if not self.remaining or url not in self.remaining:
                        raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
                    self.remaining.remove(url)
            final = type(request)('GET', url, headers={'authorization': auth}, extensions=request.extensions)
        if self.verify() != grant:
            raise RuntimeError('CONNECTOR_AUTH_CHANGED')
        return final

    def expand(self, listing):
        if INBOX in self.approvals or self.remaining is not None:
            raise RuntimeError('CONNECTOR_REVIEW_REQUIRED')
        items = listing.get('messages', [])[:self.scope['limit']]
        self.remaining = {INBOX + '/' + v['id'] + '?' + urlencode(METADATA, doseq=True)
                          for v in items if re.fullmatch('[a-fA-F0-9]{1,128}', v.get('id', ''))}


@contextmanager
def using(review):
    token = _active.set(review)
    try:
        yield
    finally:
        _active.reset(token)


def current():
    return _active.get()


@contextmanager
def request_scope():
    token = _pending.set(current())
    try:
        yield
    finally:
        _pending.reset(token)


def protect(request):
    review = _pending.get()
    if review is None:
        return None
    _pending.set(None)
    return review.dispatch(request)
