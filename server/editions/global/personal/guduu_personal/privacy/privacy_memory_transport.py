# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One exact index request, reviewed in its authenticated personal task."""
import contextvars
import hashlib
import json
from contextlib import contextmanager

from platform_endpoint import approved_endpoint

_expected = contextvars.ContextVar('index_egress_request', default=None)


@contextmanager
def index_request(actor, base, url, method, suffix, body):
    operation = {('POST','/memories'): 'retain', ('POST','/memories/recall'): 'recall',
                 ('DELETE',''): 'delete'}.get((method,suffix))
    token = _expected.set((actor,base,url,method,operation,body))
    try:
        yield
    finally:
        _expected.reset(token)


_admission = contextvars.ContextVar('index_admission', default=None)


@contextmanager
def on_dispatch(callback):
    token = _admission.set(callback)
    try:
        yield
    finally:
        _admission.reset(token)


def protect(request):
    from guduu_personal.privacy import privacy_boundary as boundary
    expected = _expected.get()
    if expected is None:
        return None
    from guduu_personal.billing import task_budget
    from guduu_personal.privacy import privacy_tasks
    from guduu_personal.privacy import privacy_pairing
    actor,base,url,method,operation,original = expected
    if (not operation or not base.endswith('/memory') or
            not approved_endpoint(base.removesuffix('/memory')+'/personal-dialogue/v1') or
            not url.startswith(base+'/v1/default/banks/guduu-') or
            str(request.url) != url or request.method != method):
        raise RuntimeError('LOCAL_PRIVACY_PATH_UNSUPPORTED')
    context = task_budget._context.get()
    if not context or context[1] != actor or task_budget.background_scope.get():
        raise RuntimeError('MEMORY_PRIVACY_TASK_REQUIRED')
    host,owner,task = context
    scope = hashlib.sha256((str(host.ROOT)+'\0'+owner).encode()).hexdigest()
    if boundary._scope.get() != scope or not privacy_pairing.required():
        raise RuntimeError('MEMORY_PRIVACY_TASK_REQUIRED')
    actual = json.loads(request.content) if request.content else None
    if actual != original:
        raise RuntimeError('LOCAL_PRIVACY_PAYLOAD_CHANGED')
    from guduu_personal.privacy import ordinary_turn
    if ordinary_turn.covers_memory(actor, operation):
        # Recall/retain of the owner's own bank inside their main-chat turn: no card.
        headers = {'authorization':request.headers['authorization'],'accept':'application/json'}
        final = type(request)(method,url,headers=headers,json=actual,extensions=request.extensions)
        if _admission.get() is not None:
            _admission.get()()
        return final
    envelope = {'schema':'sovereign-egress-v1','target':url,
                'scope':hashlib.sha256(('memory-index-v1\0'+scope+'\0'+task).encode()).hexdigest(),
                'payload':{'operation':operation,'body':actual}}
    card = privacy_tasks.preflight_body(envelope, media=False)
    task_budget.ensure_dispatch()
    response = boundary.gateway('consume',envelope)
    payload = response.get('payload')
    if (response.get('id') != card['id'] or response.get('digest') != card['digest'] or
            payload != card['payload'] or payload.get('operation') != operation):
        raise RuntimeError('LOCAL_PRIVACY_RECEIPT_INVALID')
    headers = {'authorization':request.headers['authorization'],'accept':'application/json'}
    final = type(request)(method,url,headers=headers,json=payload['body'],extensions=request.extensions)
    if _admission.get() is not None:
        _admission.get()()
    return final
