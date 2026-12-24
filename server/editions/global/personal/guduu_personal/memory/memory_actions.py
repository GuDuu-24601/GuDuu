# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit memory writes within the authenticated route's existing transaction.

This module neither discovers memories nor enables automatic saving. Caller policy
chooses the capacity; production keeps its current limit and confirmation semantics.
"""
import uuid
from guduu_personal.memory import memory

ACTIONS = frozenset(('memory_preferences', 'memory_accept', 'memory_reject',
                     'memory_save', 'memory_toggle', 'memory_delete'))


def handle(service, c, actor, a, body, *, capacity=None):
    action = body.get('action')
    if type(action) is not str or action not in ACTIONS:
        raise service.Rejected('INVALID_REQUEST')
    if body.get('revision') != a['revision']:
        raise service.Rejected('CHANGED', 409)
    if action=='memory_preferences':
        if set(body)!={'action','revision','enabled'} or type(body['enabled'])!=bool:raise service.Rejected('INVALID_REQUEST')
        a.update(suggestions_enabled=body['enabled'],revision=uuid.uuid4().hex)
        if not body['enabled']:a['memory_suggestions']=[]
        service.save(c,actor,a);return service.snapshot(c,actor)
    if action in ('memory_accept','memory_reject'):
        allowed={'action','revision','id'} | ({'content','enabled','expires_at','pinned','replaces','keep_both'} if action=='memory_accept' else set())
        if action=='memory_accept' and 'profile' in body:allowed.add('profile')
        if set(body)!=allowed:raise service.Rejected('INVALID_REQUEST')
        suggestion=next((v for v in a.get('memory_suggestions',[]) if v['id']==body['id']),None)
        if not suggestion:raise service.Rejected('NOT_FOUND',404)
        if action=='memory_reject':memory.suppress(a,suggestion['content'])
        else:
            edited = body.get('content') != suggestion['content']
            try:_mutate(a,'memory_save',body,'manual' if edited else 'confirmed_suggestion',None if edited else suggestion['turn'],capacity=capacity)
            except memory.MemoryError as exc:raise service.Rejected(str(exc),409)
            c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
        a['memory_suggestions']=[v for v in a.get('memory_suggestions',[]) if v['id']!=body['id']]
        a['revision']=uuid.uuid4().hex;service.save(c,actor,a)
        return service.snapshot(c,actor)
    if action in ('memory_save','memory_toggle','memory_delete'):
        required={'action','revision','id'} | ({'content','enabled'} if action=='memory_save' else {'enabled'} if action=='memory_toggle' else set())
        optional={'expires_at','pinned','replaces','keep_both','profile'} if action=='memory_save' else set()
        if not required<=set(body) or set(body)-required-optional:raise service.Rejected('INVALID_REQUEST')
        try:_mutate(a,action,body,capacity=capacity)
        except memory.MemoryError as exc:raise service.Rejected(str(exc),404 if str(exc)=='NOT_FOUND' else 409)
        service.save(c,actor,a)
        c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
        return service.snapshot(c,actor)


def _mutate(account, *args, capacity):
    # Older deployed engines have no capacity keyword. Preserve their own policy.
    options = {} if capacity is None else {'limit': capacity()}
    return memory.mutate(account, *args, **options)
