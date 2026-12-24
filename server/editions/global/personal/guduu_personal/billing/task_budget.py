# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Request-scoped durable checkpoints. Content is encrypted using the host account key."""
from contextvars import ContextVar
import hashlib
import json
import os

background_scope = ContextVar('goal_background_reasoning',default=False)
_context = ContextVar('personal_budget_context', default=None)
_expected = ContextVar('personal_budget_expected',default=None)

class BudgetPause(BaseException):
    """Control flow, not a provider failure; must survive generic retry/error handlers."""
    def __init__(self, quote):self.quote=quote

def enabled():return os.environ.get('PERSONAL_UNIFIED_USAGE')=='1'

def begin(host,owner,task):
    _expected.set(None)
    return _context.set((host,owner,task))
def end(token):_context.reset(token)
def task_id(fallback):
    value=_context.get()
    return value[2] if value else fallback

def key(kind,value):return hashlib.sha256(json.dumps([kind,value],sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()

def checkpoint(identity, value=None, *, write=False):
    context=_context.get()
    from guduu_personal.privacy import privacy_tasks
    if not (enabled() or privacy_tasks.enabled()) or context is None:return None
    host,owner,task=context
    with host.database() as c:
        c.execute('CREATE TABLE IF NOT EXISTS budget_checkpoints(owner TEXT,task TEXT,identity TEXT,document TEXT,PRIMARY KEY(owner,task,identity))')
        slot='budget:'+task+':'+identity
        if write:
            c.execute('INSERT OR REPLACE INTO budget_checkpoints VALUES(?,?,?,?)',(owner,task,identity,host.seal(owner,slot,value)))
            return value
        row=c.execute('SELECT document FROM budget_checkpoints WHERE owner=? AND task=? AND identity=?',(owner,task,identity)).fetchone()
        return host.unseal(owner,slot,row['document']) if row else None

async def cached_generate(call,settings,*args,**kwargs):
    from guduu_personal.privacy.privacy_tasks import PrivacyPause
    # Include full context and consent revision; provider credentials are never persisted.
    identity=key('generate',[args, {k:v for k,v in kwargs.items() if k!='cancelled'}])
    saved=checkpoint(identity)
    if saved and 'result' in saved:return saved['result']
    if saved and saved.get('uncertain'):raise RuntimeError('TASK_CHECKPOINT_UNCERTAIN')
    checkpoint(identity,{'uncertain':True},write=True)
    try:result=await call(settings,*args,**kwargs)
    except (BudgetPause,PrivacyPause):
        checkpoint(identity,{'paused':True},write=True)
        raise
    checkpoint(identity,{'result':result},write=True)
    return result


def account_fingerprint(account):
    value={k:v for k,v in account.items() if k not in ('count','day','revision','thread')}
    # Authorized read caches and same-grant OAuth renewal are server observations,
    # not new consent. Retain generation, scopes, reauth, account identity, token
    # presence, and every unknown field so revocations still close admission.
    for name in ('google','x','notion','dropbox','slack'):
        field=name+'_connection';connection=value.get(field)
        if type(connection) is dict:
            transient={'cache','history_cache','cursor','read_lease','refreshing','expires','access_token','refresh_token'}
            value[field]={k:v for k,v in connection.items() if k not in transient}
            value[field]['credential_presence']={k:bool(connection.get(k)) for k in ('access_token','refresh_token')}
    return key('account',value)


def capture_context():
    value=_context.get()
    from guduu_personal.privacy import privacy_tasks
    if not (enabled() or privacy_tasks.enabled()) or value is None:return
    host,owner,task=value
    with host.database() as c:a=host.account(c,owner)
    _expected.set(account_fingerprint(a))

def ensure_dispatch():
    value=_context.get()
    from guduu_personal.privacy import privacy_tasks
    if value is None or (not enabled() and not privacy_tasks.enabled() and not background_scope.get()):return
    host,owner,task=value
    with host.database() as c:
        row=c.execute('SELECT thread,status FROM turns WHERE actor=? AND id=?',(owner,task)).fetchone()
        a=host.account(c,owner)
        if background_scope.get():
            from guduu_personal.goals import goal_replanning
            from guduu_personal.goals import goal_investigation
            from guduu_personal.goals import routines
            from guduu_personal.channel import private_chat
            validator={'investigation':goal_investigation.allowed,'routine':routines.allowed,'private_chat':private_chat.allowed}.get(background_scope.get(),goal_replanning.allowed)
            if not validator(host,c,owner,task):raise RuntimeError('TASK_STOPPED')
        elif not row or row['status']!='pending' or row['thread']!=a['thread'] or not a['enabled']:raise RuntimeError('TASK_STOPPED')
        from guduu_personal.privacy import privacy_pairing
        if privacy_pairing.required():
            document=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',(owner,task)).fetchone()
            doc=host.unseal(owner,task,document['document']) if document else {}
            from guduu_personal.channel import main_chat_send
            approval=main_chat_send.device_approval(owner,task) or doc.get('privacy_device_approval')
            if approval is None and not background_scope.get():
                # The owner's paired device signed this very send at admission. When the plain
                # send defers to the full turn, that turn's own foreground steps carry the same
                # approval; check_current below still requires the device to remain paired.
                approval=doc.get('goal_source_device')
            if background_scope.get() == 'investigation':
                from guduu_personal.goals import goal_evidence_transport
                approval = goal_evidence_transport._device.get() or approval
            if background_scope.get() == 'routine':
                from guduu_personal.goals import routines
                approval = routines._device.get()
            if background_scope.get() == 'private_chat':
                from guduu_personal.channel import private_chat
                approval = private_chat._device.get()
            privacy_pairing.check_current(host,c,owner,approval)
        if _expected.get() is not None and account_fingerprint(a)!=_expected.get():raise RuntimeError('TASK_CONTEXT_CHANGED')
    if not enabled():return
    store=host.stripe_billing.store(host.ROOT)
    with store.tx() as c:
        from guduu_personal.billing import budget_scopes
        task=budget_scopes.root(c,owner,task)
        budget_scopes.check_guard(c,owner,task,0)
        row=c.execute('SELECT state FROM task_budgets WHERE owner=? AND task=?',(owner,task)).fetchone()
        if row and row['state']!='open':raise RuntimeError('TASK_STOPPED')


def has_context():return _context.get() is not None


def cleanup(c,owner,task):
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='budget_checkpoints'").fetchone():
        c.execute('DELETE FROM budget_checkpoints WHERE owner=? AND task=?',(owner,task))
