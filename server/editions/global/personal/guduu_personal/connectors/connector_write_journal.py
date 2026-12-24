# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable confirmed writes with read-only recovery and no automatic replay.

Adapters must preflight/read without external writes. Only dispatch may write.
This module is not a model tool and does not schedule or authorize new work.
"""
import hashlib
import json
import re
import time
import uuid
from contextlib import contextmanager

KIND = 'connector-write:'


class NotDispatched(Exception):
    """A failure that provably happened before any provider write started."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def failure_code(error):
    code = getattr(error, 'code', None) or str(error)
    return code if isinstance(code, str) and re.fullmatch('[A-Z0-9_]{1,64}', code) else 'PRECONDITION_FAILED'


@contextmanager
def before_write():
    """Wrap adapter work that runs strictly before the provider write call.

    Anything raised inside (login/binding rechecks, refresh busy, re-preflight
    target changes) is recorded as not dispatched instead of uncertain.
    """
    try:
        yield
    except NotDispatched:
        raise
    except Exception as error:
        raise NotDispatched(failure_code(error)) from error


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_connector_writes ('
              'actor TEXT,id TEXT,state TEXT,updated REAL,document TEXT,'
              'PRIMARY KEY(actor,id))')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def load(app,c,actor,ident):
    row=c.execute('SELECT * FROM personal_connector_writes WHERE actor=? AND id=?',(actor,ident)).fetchone()
    if row is None:raise app.Rejected('WRITE_NOT_FOUND',404)
    return row,app.unseal(actor,KIND+ident,row['document'])


def save(app,c,actor,ident,state,data,reason):
    now=time.time()
    data.setdefault('history',[]).append({'state':state,'reason':reason,'at':now})
    data['history']=data['history'][-40:]
    c.execute('UPDATE personal_connector_writes SET state=?,updated=?,document=? WHERE actor=? AND id=?',
              (state,now,app.seal(actor,KIND+ident,data),actor,ident))


def project(row,data):
    return {'id':row['id'],'state':row['state'],'operation':data['operation'],
            'payload':data['payload'],'preview':data['preview'],'digest':data['digest'],
            'expires':data['expires'],'history':data.get('history',[]),
            'receipt':data.get('receipt'), 'failure':data.get('failure'), 'can_confirm':row['state']=='prepared' and data['expires']>time.time(),
            'can_recover':row['state'] in ('dispatching','uncertain','accepted','needs_input')}


def source_allowed(c,actor,data):
    source=data.get('source')
    if not source:return True
    return bool(c.execute('SELECT 1 FROM turns t JOIN conversations v ON v.actor=t.actor AND v.id=t.thread WHERE t.actor=? AND t.thread=? AND t.id=? AND t.status=? AND NOT EXISTS (SELECT 1 FROM deleted_conversations d WHERE d.actor=t.actor AND d.id=t.thread)',(actor,source['thread'],source['turn'],'succeeded')).fetchone())


def current(app,actor,adapter,data):
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    with app.database() as c:
        if not source_allowed(c,actor,data):raise app.Rejected('WRITE_SOURCE_UNAVAILABLE',409)
        if app.account(c,actor).get('enabled') is False:raise app.Rejected('ACCOUNT_DISABLED',409)
        if adapter.binding(app.account(c,actor))!=data['binding']:raise app.Rejected('WRITE_CONNECTION_CHANGED',409)


def prepare(app,actor,ident,operation,payload,adapter,source=None):
    if type(ident) is not str or len(ident)!=32 or any(v not in '0123456789abcdef' for v in ident):raise app.Rejected('INVALID_REQUEST')
    clean=adapter.validate(payload)
    # Existing IDs never acquire fresh permission or overwrite their original data.
    with app.database() as c:
        row=c.execute('SELECT * FROM personal_connector_writes WHERE actor=? AND id=?',(actor,ident)).fetchone()
        if row:
            data=app.unseal(actor,KIND+ident,row['document'])
            if data['operation']!=operation or data['payload']!=clean or data.get('source')!=source:raise app.Rejected('WRITE_CHANGED',409)
            return project(row,data)
    preview,binding=adapter.preflight(app,actor,clean)
    if not binding:raise app.Rejected('WRITE_CONNECTION_REQUIRED',409)
    data={'operation':operation,'payload':clean,'preview':preview,'binding':binding,
          'source':source,'nonce':str(uuid.uuid4()),'expires':time.time()+600,'history':[]}
    data['digest']=digest({k:data[k] for k in ('operation','payload','preview','binding','nonce','expires','source')})
    current(app,actor,adapter,data)
    with app.database() as c:
        c.execute('INSERT OR IGNORE INTO personal_connector_writes VALUES (?,?,?,?,?)',
                  (actor,ident,'prepared',time.time(),app.seal(actor,KIND+ident,data)))
        row,saved=load(app,c,actor,ident)
        if saved['operation']!=operation or saved['payload']!=clean or saved.get('source')!=source:raise app.Rejected('WRITE_CHANGED',409)
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        return project(row,saved)


def confirm(app,actor,ident,expected,consent,adapter):
    if consent is not True or type(expected) is not str:raise app.Rejected('CONSENT_REQUIRED')
    with app.database() as c:
        row,data=load(app,c,actor,ident)
        if data['digest']!=expected:raise app.Rejected('WRITE_CHANGED',409)
        if row['state']!='prepared':return project(row,data)
        if data['expires']<=time.time():raise app.Rejected('WRITE_PREVIEW_EXPIRED',409)
    current(app,actor,adapter,data)
    # Membership, destination and scope can change after the preview was shown.
    preview,binding=adapter.preflight(app,actor,data['payload'])
    if binding!=data['binding'] or preview!=data['preview']:raise app.Rejected('WRITE_CHANGED',409)
    current(app,actor,adapter,data)
    if hasattr(adapter,'reserve'):
        data['reserved']=adapter.reserve(app,actor,data)
        current(app,actor,adapter,data)
    with app.database() as c:
        row,latest=load(app,c,actor,ident)
        if row['state']!='prepared':return project(row,latest)
        if latest['digest']!=expected or latest['expires']<=time.time():raise app.Rejected('WRITE_CHANGED',409)
        if not source_allowed(c,actor,data):raise app.Rejected('WRITE_SOURCE_UNAVAILABLE',409)
        if app.account(c,actor).get('enabled') is False:raise app.Rejected('ACCOUNT_DISABLED',409)
        if adapter.binding(app.account(c,actor))!=data['binding'] or app.identify()!=actor:raise app.Rejected('WRITE_CONNECTION_CHANGED',409)
        save(app,c,actor,ident,'dispatching',data,'owner_confirmed')
    # The durable dispatch claim is committed before touching the external service.
    try:
        with before_write():
            current(app,actor,adapter,data)
        remote=adapter.dispatch(app,actor,data)
        with app.database() as c:
            row,latest=load(app,c,actor,ident)
            latest['remote']=remote
            save(app,c,actor,ident,'accepted',latest,'provider_accepted_pending_readback')
    except NotDispatched as error:
        # Nothing reached the provider. The write is closed as failed; a retry
        # needs a new preview and a new explicit confirmation.
        with app.database() as c:
            row,latest=load(app,c,actor,ident)
            latest['failure']=error.code
            save(app,c,actor,ident,'failed',latest,'not_dispatched')
        return status(app,actor,ident)
    except Exception:
        with app.database() as c:
            row,latest=load(app,c,actor,ident)
            save(app,c,actor,ident,'uncertain',latest,'write_result_unconfirmed')
        return status(app,actor,ident)
    return recover(app,actor,ident,adapter)


def status(app,actor,ident):
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    with app.database() as c:
        row,data=load(app,c,actor,ident)
        return project(row,data)


def recover(app,actor,ident,adapter):
    with app.database() as c:
        row,data=load(app,c,actor,ident)
        if row['state'] not in ('dispatching','uncertain','accepted','needs_input'):return project(row,data)
        # Do not race an in-flight dispatch. A crashed process becomes recoverable.
        if row['state']=='dispatching' and time.time()-row['updated']<60:return project(row,data)
    current(app,actor,adapter,data)
    try:receipt=adapter.readback(app,actor,data)
    except Exception:receipt=None
    current(app,actor,adapter,data)
    with app.database() as c:
        row,latest=load(app,c,actor,ident)
        if row['state']=='verified':return project(row,latest)
        if receipt is not None:
            latest['receipt']=receipt
            save(app,c,actor,ident,'verified',latest,'provider_readback_verified')
        else:save(app,c,actor,ident,'uncertain',latest,'readback_unconfirmed_no_replay')
        return project(*load(app,c,actor,ident))


def cancel(app,actor,ident,expected):
    with app.database() as c:
        row,data=load(app,c,actor,ident)
        if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
        if data['digest']!=expected:raise app.Rejected('WRITE_CHANGED',409)
        if row['state']=='cancelled':return project(row,data)
        if row['state']!='prepared':raise app.Rejected('WRITE_ALREADY_DISPATCHED',409)
        save(app,c,actor,ident,'cancelled',data,'owner_cancelled_before_dispatch')
        return project(*load(app,c,actor,ident))
