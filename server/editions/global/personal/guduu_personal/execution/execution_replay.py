# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in encrypted original execution tapes. Export only; never execute online.

Transport headers and account credentials are never recorded. Original content
may itself be sensitive: tapes expire after 24 hours and obey source revocation.
"""
from contextvars import ContextVar
import hashlib
import base64
import json
import logging
import sqlite3
import time
import uuid

_scope = ContextVar('original_execution_replay', default=None)
RETENTION = 86400
MAX_EVENT = 8 * 1024 * 1024
MAX_TURN = 12 * 1024 * 1024
MAX_OWNER = 64 * 1024 * 1024
MAX_EVENTS = 256
KINDS = {'request', 'agent_loop', 'loop_model', 'loop_tool', 'loop_validation', 'loop_cancel', 'loop_clock',
         'http_request', 'http_response', 'http_stream', 'sdk_response', 'delivery', 'generation'}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_replay(actor TEXT,turn TEXT,created REAL,expires REAL,state TEXT,bytes INTEGER,events INTEGER,authority TEXT,history_epoch TEXT,PRIMARY KEY(actor,turn))')
    c.execute('CREATE TABLE IF NOT EXISTS personal_replay_event(seq INTEGER PRIMARY KEY,actor TEXT,turn TEXT,document TEXT)')
    c.execute('CREATE INDEX IF NOT EXISTS personal_replay_event_source ON personal_replay_event(actor,turn,seq)')


def _source(host,c,actor,turn):
    row=c.execute('SELECT * FROM turns WHERE actor=? AND id=?',(actor,turn)).fetchone()
    if not row or c.execute('SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?',(actor,row['thread'])).fetchone():
        return None
    doc=host.unseal(actor,turn,row['document'])
    account=c.execute('SELECT document FROM accounts WHERE actor=?',(actor,)).fetchone()
    if not account:return None
    current=host.unseal(actor,'account',account['document'])
    from guduu_personal.billing import task_budget
    binding=None
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='personal_replay'").fetchone():
        binding=c.execute('SELECT authority,history_epoch FROM personal_replay WHERE actor=? AND turn=?',(actor,turn)).fetchone()
    authority=binding['authority'] if binding else doc.get('replay_authority')
    epoch=binding['history_epoch'] if binding else doc.get('replay_history_epoch')
    if authority!=task_budget.account_fingerprint(current) or epoch!=history_epoch(c,actor):return None
    if any(doc.get(key,0)!=current.get(key,0) for key in ('memory_revision','rules_revision','skills_revision')):
        return None
    return doc


def begin(host,actor,turn,enabled,*,resuming=False):
    token=_scope.set(None)
    if enabled is not True:return token
    try:
        with host.database() as c:
            install(c)
            if not _source(host,c,actor,turn):return token
            exists=c.execute('SELECT * FROM personal_replay WHERE actor=? AND turn=?',(actor,turn)).fetchone()
            now=time.time()
            if exists:
                if not resuming or exists['state']!='paused' or exists['expires']<=now:return token
                c.execute("UPDATE personal_replay SET state='recording' WHERE actor=? AND turn=?",(actor,turn))
            else:
                if resuming:return token
                doc=_source(host,c,actor,turn)
                c.execute('INSERT INTO personal_replay VALUES(?,?,?,?,?,?,?,?,?)',(actor,turn,now,now+RETENTION,'recording',0,0,doc['replay_authority'],doc['replay_history_epoch']))
        _scope.set((host,actor,turn))
    except (sqlite3.Error,OSError):
        logging.getLogger(__name__).warning('Replay recording unavailable')
    return token


def end(token):
    _scope.reset(token)


def record(kind, value, *, operation=None, parent=None):
    scope=_scope.get()
    if scope is None:return None
    if kind not in KINDS:raise ValueError('INVALID_REPLAY_KIND')
    host,actor,turn=scope
    identity=operation or uuid.uuid4().hex
    event={'kind':kind,'operation':identity,'parent':parent,'value':value}
    try:
        raw=encoded(event);size=len(raw.encode())
        with host.database() as c:
            if not _source(host,c,actor,turn):
                _delete(c,actor,turn)
                return None
            if size>MAX_EVENT:
                c.execute("UPDATE personal_replay SET state='incomplete' WHERE actor=? AND turn=? AND state!='deleted'",(actor,turn));return None
            changed=c.execute("UPDATE personal_replay SET bytes=bytes+?,events=events+1 WHERE actor=? AND turn=? AND state='recording' AND expires>? AND bytes+?<=? AND events<?",(size,actor,turn,time.time(),size,MAX_TURN,MAX_EVENTS)).rowcount
            if not changed:
                c.execute("UPDATE personal_replay SET state='incomplete' WHERE actor=? AND turn=? AND state!='deleted'",(actor,turn));return None
            c.execute('INSERT INTO personal_replay_event(actor,turn,document) VALUES(?,?,?)',
                      (actor,turn,host.seal(actor,'replay:'+turn,json.loads(raw))))
            while c.execute('SELECT COALESCE(sum(bytes),0) FROM personal_replay WHERE actor=?',(actor,)).fetchone()[0]>MAX_OWNER:
                old=c.execute('SELECT turn FROM personal_replay WHERE actor=? ORDER BY created,turn LIMIT 1',(actor,)).fetchone()[0]
                _delete(c,actor,old)
        return identity
    except (sqlite3.Error,OSError,ValueError,TypeError):
        # A diagnostic failure must never change an external action into a retry.
        logging.getLogger(__name__).warning('Replay event unavailable')
        try:
            with host.database() as c:c.execute("UPDATE personal_replay SET state='incomplete' WHERE actor=? AND turn=? AND state!='deleted'",(actor,turn))
        except (sqlite3.Error,OSError):pass
        return None


def finish(status):
    scope=_scope.get()
    if scope is None:return
    host,actor,turn=scope
    record('delivery',{'status':status})
    try:
        with host.database() as c:
            c.execute("UPDATE personal_replay SET state=? WHERE actor=? AND turn=? AND state='recording'",('paused' if status=='budget_paused' else 'captured',actor,turn))
    except (sqlite3.Error,OSError):
        logging.getLogger(__name__).warning('Replay finalization unavailable')


def _delete(c,actor,turn):
    c.execute('DELETE FROM personal_replay_event WHERE actor=? AND turn=?',(actor,turn))
    return c.execute('DELETE FROM personal_replay WHERE actor=? AND turn=?',(actor,turn)).rowcount


def purge(host):
    with host.database() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='personal_replay'").fetchone():return 0
        removed=0
        for row in c.execute('SELECT actor,turn,expires,state FROM personal_replay').fetchall():
            if row['expires']<=time.time() or (row['state']!='deleted' and not _source(host,c,row['actor'],row['turn'])):
                removed+=_delete(c,row['actor'],row['turn'])
        return removed


def query(host,actor,body):
    if set(body)!={'action','turn'} or body['action'] not in ('execution_replay','execution_replay_delete') or type(body['turn']) is not str or len(body['turn'])>100:
        raise host.Rejected('INVALID_REQUEST')
    with host.database() as c:
        install(c)
        source=_source(host,c,actor,body['turn'])
        row=c.execute('SELECT * FROM personal_replay WHERE actor=? AND turn=?',(actor,body['turn'])).fetchone()
        if host.identify()!=actor:raise host.Rejected('LOGIN_REQUIRED',401)
        if body['action']=='execution_replay_delete':
            if not row:raise host.Rejected('NOT_FOUND',404)
            c.execute('DELETE FROM personal_replay_event WHERE actor=? AND turn=?',(actor,body['turn']))
            c.execute("UPDATE personal_replay SET state='deleted',bytes=0,events=0 WHERE actor=? AND turn=?",(actor,body['turn']))
            return host.jsonify({'deleted':True})
        if not source or not row or row['expires']<=time.time() or row['state']=='deleted':raise host.Rejected('NOT_FOUND',404)
        events=[host.unseal(actor,'replay:'+body['turn'],v['document']) for v in c.execute('SELECT document FROM personal_replay_event WHERE actor=? AND turn=? ORDER BY seq',(actor,body['turn']))]
        original=next((e['value'].get('document',{}) for e in reversed(events) if e['kind']=='generation'),{})
        reads=original.get('authorized_read_results',{})
        from guduu_personal.search import authorized_read_tools
        current=host.unseal(actor,'account',c.execute('SELECT document FROM accounts WHERE actor=?',(actor,)).fetchone()[0])
        if not authorized_read_tools.fresh(host,c,actor,current,reads):raise host.Rejected('REPLAY_SOURCE_CHANGED',409)
        value={'version':1,'turn':body['turn'],'state':row['state'],'expires':row['expires'],
               'events':events,'source_status':c.execute('SELECT status FROM turns WHERE actor=? AND id=?',(actor,body['turn'])).fetchone()[0],'original_content':True,
               'authorization_to_execute':False}
        value['sha256']=hashlib.sha256(encoded(value).encode()).hexdigest()
    try:
        from guduu_personal.connectors import connector_tools; from guduu_personal.goals import task_reports
        connector_tools.authorize(host,actor,reads)
        task_reports.authorize(host,actor,[room for result in reads.values() for room in result.get('rooms',[])])
    except Exception:
        raise host.Rejected('REPLAY_SOURCE_CHANGED',409) from None
    if host.identify()!=actor:raise host.Rejected('LOGIN_REQUIRED',401)
    return host.app.response_class(encoded(value),mimetype='application/json')


async def http_request(request):
    """HTTPX request hook: exact body only, excluding URL/authentication headers."""
    if _scope.get() is not None:
        request.extensions['guduu_replay_operation']=record('http_request',{'body_base64':base64.b64encode(request.content).decode('ascii')})


async def http_response(response):
    if _scope.get() is None:return
    # Streaming is captured by the application loop; do not buffer its SSE here.
    if response.headers.get('content-type','').split(';')[0]=='text/event-stream':return
    await response.aread()
    record('http_response',{'status':response.status_code,'body_base64':base64.b64encode(response.content).decode('ascii')},operation=response.request.extensions.get('guduu_replay_operation'))


def resume(host,actor,turn):
    token=_scope.set(None)
    try:
        with host.database(readonly=True) as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name='personal_replay'").fetchone():return token
            if c.execute("SELECT 1 FROM personal_replay WHERE actor=? AND turn=? AND state='recording' AND expires>?",(actor,turn,time.time())).fetchone():
                _scope.set((host,actor,turn))
    except (sqlite3.Error,OSError):pass
    return token


def statuses(c,actor):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='personal_replay'").fetchone():return {}
    return {r['turn']:{'state':r['state'],'expires':r['expires']} for r in
            c.execute('SELECT turn,state,expires FROM personal_replay WHERE actor=? AND expires>? AND state!=\'deleted\'',(actor,time.time()))}


def history_epoch(c,actor):
    return hashlib.sha256(encoded([tuple(r) for r in c.execute('SELECT id,deleted FROM deleted_conversations WHERE actor=? ORDER BY id',(actor,))]).encode()).hexdigest()


class StreamCapture:
    def __init__(self):
        self.frames=[];self.size=0;self.overflow=False
    def append(self,event):
        if _scope.get() is None or self.overflow:return
        try:self.size+=len(encoded(event).encode())
        except (ValueError,TypeError):self.overflow=True;return
        if self.size>1000000:
            self.overflow=True;return
        self.frames.append(json.loads(encoded(event)))
    def finish(self,complete):
        record('http_stream',{'frames':self.frames,'complete':complete,'overflow':self.overflow})
        if self.overflow and _scope.get() is not None:
            host,actor,turn=_scope.get()
            try:
                with host.database() as c:c.execute("UPDATE personal_replay SET state='incomplete' WHERE actor=? AND turn=? AND state!='deleted'",(actor,turn))
            except (sqlite3.Error,OSError):pass
