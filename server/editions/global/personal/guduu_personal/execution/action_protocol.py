# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed v1 action dispatch; existing handlers own transactions and authority.

A returned handler is not evidence of task completion. Never retry a handler,
normalize away uncertainty, or introduce a second billing/confirmation journal.
"""
from contextvars import ContextVar
from functools import wraps
from guduu_personal.domain_imports import import_module
import time

VERSION=1
_observer=ContextVar('action_protocol_observer',default=None)
ROUTES={
 'gmail_send':('gmail_outbox','handle'), 'gmail_check':('gmail_outbox','handle'),
 'goal_automation':('goal_automation','approve'),
 'goal_automation_result':('goal_automation','result'),
 'goal_automation_retry':('goal_automation','retry_read'),
 'goal_automation_review':('goal_automation','review'),
 'goal_execution_review':('goal_execution','review'),
 'goal_schedule':('goal_followup','handle_settings'),
 **{name:('connector_writes','handle') for name in ('connector_write_prepare','connector_write_confirm','connector_write_status','connector_write_recover','connector_write_cancel','connector_write_list')},
 **{name:('memory_actions','handle') for name in ('memory_preferences','memory_accept','memory_reject','memory_save','memory_toggle','memory_delete')},
}
READS=frozenset(('gmail_check','connector_write_status','connector_write_recover','connector_write_list'))
MEMORY=frozenset(name for name,(module,_) in ROUTES.items() if module=='memory_actions')


def catalog():
    return [{'id':name,'version':VERSION,'handler':module+'.'+method,
             'input':{'envelope':'action and revision; exact operation fields checked by handler'},
             'output':'existing source-bound receipt or snapshot; returned is not completed',
             'effect':'read_reconcile' if name in READS else 'prepare' if name=='connector_write_prepare' else 'write' if name in ('gmail_send','connector_write_confirm') else 'state_change',
             'authority':'authenticated owner and existing handler scope/revision checks',
             'confirmation':'existing read permission; no new write grant' if name in READS else 'prepares a draft; separate confirmation before dispatch' if name=='connector_write_prepare' else 'existing exact-draft or revision-bound user action',
             'cost':'existing ledger/provider policy; no additional charge or reservation',
             'timeout':'existing adapter timeout; uncertain results remain unresolved',
             'cancellation':'existing journal transition; completed effects are retained',
             'recovery':'existing status/readback or explicit revision-bound retry; never automatic replay'}
            for name,(module,method) in sorted(ROUTES.items())]


def _observe(event):
    callback=_observer.get()
    if callback:
        try:callback(event)
        except Exception:pass


def invoke(service,actor,body,handler,*,transaction=None,account=None,capacity=None):
    action=body.get('action') if type(body) is dict else None
    if type(action) is not str or action not in ROUTES:
        raise service.Rejected('INVALID_REQUEST')
    if action!='goal_automation_result' and type(body.get('revision')) is not str:
        raise service.Rejected('INVALID_REQUEST')
    if service.identify()!=actor:raise service.Rejected('LOGIN_REQUIRED',401)
    if (action in MEMORY)!=(transaction is not None):raise service.Rejected('INVALID_REQUEST')
    from guduu_personal.catalog import launch_policy
    launch_policy.guard_action(service, body)
    started=time.monotonic();outcome='raised'
    try:
        if action in MEMORY:
            options={} if capacity is None else {'capacity':capacity}
            result=handler(service,transaction,actor,account,body,**options)
        else:result=handler(service,actor,body)
        # Preserve native receipts and unknown states exactly; no post-write
        # serialization failure may masquerade as permission to dispatch again.
        if service.identify()!=actor:raise service.Rejected('LOGIN_REQUIRED',401)
        outcome='returned'
        return result
    finally:
        _observe({'version':VERSION,'action':action,'outcome':outcome,
                  'duration_ms':max(0,round((time.monotonic()-started)*1000)),
                  'automatic_retries':0})


def resolve(action):
    if type(action) is not str or action not in ROUTES or action in MEMORY:return None
    module,method=ROUTES[action]
    handler=getattr(import_module(module),method)
    @wraps(handler)
    def call(service,actor,body):
        if body.get('action')!=action:raise service.Rejected('INVALID_REQUEST')
        return invoke(service,actor,body,handler)
    return call


def describe(item):
    actions=set(item.get('actions',[]))
    return dict(item, operation_contracts=[entry for entry in catalog() if entry['id'] in actions])
