# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed confirmed-write dispatch; not callable as a model write tool."""
import re
from guduu_personal.connectors import connector_write_journal as journal
from guduu_personal.connectors import slack_write
from guduu_personal.connectors import github_write
from guduu_personal.connectors import document_writes
from guduu_personal.connectors import google_workspace

ADAPTERS={slack_write.OPERATION:slack_write,github_write.OPERATION:github_write,document_writes.NotionAppend.OPERATION:document_writes.NotionAppend,document_writes.DropboxCreate.OPERATION:document_writes.DropboxCreate}
ADAPTERS.update(google_workspace.ADAPTERS)
ACTIONS={
 'connector_write_prepare':{'id','thread','turn','operation','payload'},
 'connector_write_confirm':{'id','digest','consent'},
 'connector_write_status':{'id'},'connector_write_recover':{'id'},
 'connector_write_cancel':{'id','digest'},'connector_write_list':set(),
}


def projection(app,c,actor):
    items=[]
    for row in c.execute('SELECT * FROM personal_connector_writes WHERE actor=? ORDER BY updated DESC LIMIT 50',(actor,)):
        data=app.unseal(actor,journal.KIND+row['id'],row['document'])
        if journal.source_allowed(c,actor,data):
            items.append({'id':row['id'],'state':row['state'],'operation':data['operation'],
                          'source':data.get('source'), 'target':data['preview'].get('channel_name',data['preview'].get('repository',data['preview'].get('path',data['preview'].get('title','')))),
                          'summary':data['payload'].get('text','')[:200], 'updated':row['updated'],
                          'history':data.get('history',[]),'receipt':data.get('receipt')})
    return {'version':1,'items':items,'coverage':'latest_50','writes_require_confirmation':True}


def handle(app,actor,body):
    action=body.get('action')
    if action not in ACTIONS or set(body)!=ACTIONS[action]|{'action','revision'} or type(body['revision']) is not str:raise app.Rejected('INVALID_REQUEST')
    for field in ('id','thread','turn'):
        if field in body and (type(body[field]) is not str or not re.fullmatch('[a-f0-9]{32}',body[field])):raise app.Rejected('INVALID_REQUEST')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    if action=='connector_write_list':
        with app.database() as c:return {'connector_writes':projection(app,c,actor)}
    if action=='connector_write_prepare':
        operation=body['operation']
        if type(operation) is not str or operation not in ADAPTERS:raise app.Rejected('INVALID_REQUEST')
        source={k:body[k] for k in ('thread','turn')}
        with app.database() as c:
            if not journal.source_allowed(c,actor,{'source':source}):raise app.Rejected('WRITE_SOURCE_UNAVAILABLE',409)
        try:result=journal.prepare(app,actor,body['id'],operation,body['payload'],ADAPTERS[operation],source)
        except ValueError:raise app.Rejected('INVALID_REQUEST') from None
        except (slack_write.slack.Unavailable,github_write.github.Unavailable,document_writes.Unavailable,document_writes.notion.Unavailable,document_writes.dropbox.Unavailable,google_workspace.Unavailable,google_workspace.google.Unavailable):raise app.Rejected('CONNECTOR_WRITE_UNAVAILABLE',409) from None
    else:
        with app.database() as c:
            row,data=journal.load(app,c,actor,body['id'])
            if not journal.source_allowed(c,actor,data):raise app.Rejected('WRITE_SOURCE_UNAVAILABLE',409)
        adapter=ADAPTERS.get(data['operation'])
        if adapter is None:raise app.Rejected('WRITE_UNSUPPORTED',409)
        try:
            if action=='connector_write_confirm':result=journal.confirm(app,actor,body['id'],body['digest'],body['consent'],adapter)
            elif action=='connector_write_recover':result=journal.recover(app,actor,body['id'],adapter)
            elif action=='connector_write_cancel':result=journal.cancel(app,actor,body['id'],body['digest'])
            else:result=journal.status(app,actor,body['id'])
        except (slack_write.slack.Unavailable,github_write.github.Unavailable,document_writes.Unavailable,document_writes.notion.Unavailable,document_writes.dropbox.Unavailable,google_workspace.Unavailable,google_workspace.google.Unavailable):raise app.Rejected('CONNECTOR_WRITE_UNAVAILABLE',409) from None
    return {'connector_write':result}


class RecoveryHost:
    """Bind a worker read to the actor stored in an already-confirmed journal."""
    def __init__(self,app,actor):self.app,self.actor=app,actor
    def identify(self):return self.actor
    def __getattr__(self,key):return getattr(self.app,key)


def tick(app,now=None):
    from guduu_personal.catalog import launch_policy
    if not launch_policy.allowed('services', 'connector.write'):return 0
    """One bounded readback per cycle; never prepare, confirm or dispatch writes."""
    import time
    now=time.time() if now is None else now
    work=None
    with app.database() as c:
        rows=c.execute("SELECT * FROM personal_connector_writes WHERE state IN ('dispatching','accepted','uncertain') ORDER BY updated LIMIT 100").fetchall()
        for row in rows:
            actor=row['actor'];data=app.unseal(actor,journal.KIND+row['id'],row['document'])
            attempts=data.get('automatic_checks',0)
            if attempts>=4:
                journal.save(app,c,actor,row['id'],'needs_input',data,'automatic_readback_limit_requires_owner');continue
            if now-row['updated']<300 or now-data.get('last_automatic_check',0)<1800:continue
            adapter=ADAPTERS.get(data['operation'])
            if not adapter or not journal.source_allowed(c,actor,data):
                journal.save(app,c,actor,row['id'],'needs_input',data,'source_or_adapter_unavailable');continue
            account=app.account(c,actor)
            if not account.get('enabled') or adapter.binding(account)!=data['binding']:
                journal.save(app,c,actor,row['id'],'needs_input',data,'authorization_changed');continue
            # Claim before I/O, so process restarts and manual readback cannot storm a provider.
            data['automatic_checks']=attempts+1;data['last_automatic_check']=now
            c.execute('UPDATE personal_connector_writes SET document=? WHERE actor=? AND id=?',
                      (app.seal(actor,journal.KIND+row['id'],data),actor,row['id']))
            work=actor,row['id'],adapter
            break
    if not work:return 0
    actor,ident,adapter=work
    try:journal.recover(RecoveryHost(app,actor),actor,ident,adapter)
    except Exception:
        # Revocation or outage cannot grant a new dispatch or leak provider details.
        with app.database() as c:
            row,data=journal.load(app,c,actor,ident)
            if row['state'] in ('dispatching','accepted','uncertain'):
                journal.save(app,c,actor,ident,'uncertain',data,'automatic_readback_unavailable')
    return 1
