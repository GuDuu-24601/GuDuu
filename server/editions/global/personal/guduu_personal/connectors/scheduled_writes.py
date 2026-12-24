# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable, explicitly confirmed Gmail scheduling; never replay dispatched writes."""
import hashlib
import json
import math
import time
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from guduu_personal.connectors import gmail_outbox as mail
from guduu_personal.connectors import gmail_attachments
from guduu_personal.connectors import google_connection as google

CONTENT = ('to', 'subject', 'body', 'cc', 'bcc', 'attachments')


def install(c):
    c.execute('CREATE TABLE IF NOT EXISTS personal_scheduled_writes(actor TEXT,id TEXT,thread TEXT,revision TEXT,send_at REAL,state TEXT,updated REAL,attempt TEXT,PRIMARY KEY(actor,id))')
    c.execute('CREATE INDEX IF NOT EXISTS scheduled_write_due ON personal_scheduled_writes(state,send_at)')


def suspend_for_release(app, c, now=None):
    """Persist suspension before restart; preserve dispatched and uncertain records."""
    from guduu_personal.catalog import launch_policy
    if launch_policy.allowed('services', 'gmail.send'):
        return 0
    now = time.time() if now is None else now
    rows = c.execute("SELECT * FROM personal_scheduled_writes WHERE state IN ('scheduled','preparing')").fetchall()
    for row in rows:
        # Fence any already-running preflight before it can claim dispatch.
        c.execute("UPDATE personal_scheduled_writes SET state='blocked',updated=? WHERE actor=? AND id=?", (now, row['actor'], row['id']))
        try:
            body = body_for(row)
            doc, draft = mail.load(app, c, row['actor'], body)
        except (ValueError, app.Rejected):
            # Missing/deleted source stays fenced; never reconstruct its content.
            continue
        record(app, c, row['actor'], body, doc, draft, 'blocked', 'release_confirmation_required', now)
    return len(rows)


def original(draft):
    payload={k:draft[k] for k in CONTENT if k in draft}
    return mail.valid(payload) and hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()==draft.get('revision')


def record(app,c,actor,body,doc,draft,state,reason,now=None):
    now=time.time() if now is None else now
    draft['state']=state
    schedule=draft['schedule'];schedule['reason']=reason
    schedule.setdefault('history',[]).append({'state':state,'reason':reason,'at':now})
    schedule['history']=schedule['history'][-40:]
    mail.save(app,c,actor,body,doc)
    c.execute('UPDATE personal_scheduled_writes SET state=?,updated=? WHERE actor=? AND id=?',(state,now,actor,body['id']))


def handle(app,actor,body):
    common={'action','revision','thread','id','draft_revision','connection_binding','consent'}
    scheduling=body.get('action')=='gmail_schedule'
    required=common|({'send_at','timezone','recipient_review','attachment_review'} if scheduling else {'schedule_revision'})
    if body.get('action') not in ('gmail_schedule','gmail_schedule_cancel') or set(body)!=required or body.get('consent') is not True or any(type(body.get(k)) is not str for k in common-{'consent'}):raise app.Rejected('INVALID_REQUEST')
    if scheduling:
        at=body['send_at'];zone=body['timezone']
        if type(at) not in (int,float) or not math.isfinite(at) or type(zone) is not str or len(zone)>100:raise app.Rejected('INVALID_REQUEST')
        try:ZoneInfo(zone)
        except (ZoneInfoNotFoundError,ValueError):raise app.Rejected('INVALID_REQUEST') from None
    elif type(body['schedule_revision']) is not str:raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        account=app.account(c,actor);state=mail.connection(account);doc,draft=mail.load(app,c,actor,body)
        if account['revision']!=body['revision'] or app.identify()!=actor:raise app.Rejected('CHANGED',409)
        old=draft.get('schedule',{})
        if not scheduling:
            if old.get('revision')!=body['schedule_revision']:raise app.Rejected('CHANGED',409)
            if draft['state']=='cancelled':return {'email_draft':draft}
            if draft['state'] not in ('scheduled','preparing','blocked'):raise app.Rejected('MAIL_SEND_UNCONFIRMED',409)
            record(app,c,actor,body,doc,draft,'cancelled','owner_cancelled')
            return {'email_draft':draft}
        if not account.get('enabled') or state['binding']!=body['connection_binding'] or not state['sendable'] or not mail.address(state['email']):raise app.Rejected('GMAIL_SEND_PERMISSION_REQUIRED',409)
        if draft['state']=='blocked' and old.get('reason')=='release_confirmation_required':raise app.Rejected('MAIL_SCHEDULE_RECONFIRM_REQUIRED',409)
        if not original(draft) or body['recipient_review']!=mail.recipients(draft) or body['attachment_review']!=draft.get('attachments',[]):raise app.Rejected('MAIL_DRAFT_CHANGED',409)
        if draft['state'] in ('scheduled','preparing') and old.get('send_at')==at and old.get('timezone')==zone and old.get('binding')==state['binding']:return {'email_draft':draft}
        if draft['state'] not in ('draft','cancelled','blocked'):raise app.Rejected('MAIL_SEND_UNCONFIRMED',409)
        now=time.time()
        if not now+30<=at<=now+30*86400:raise app.Rejected('MAIL_SCHEDULE_TIME_INVALID',409)
        gmail_attachments.load(app,c,actor,body,draft.get('attachments',[]))
        revision=uuid.uuid4().hex
        draft['schedule']={'revision':revision,'send_at':at,'timezone':zone,'binding':state['binding'],'sender':state['email'],'history':old.get('history',[])[-30:]}
        c.execute('INSERT OR REPLACE INTO personal_scheduled_writes VALUES(?,?,?,?,?,?,?,?)',(actor,body['id'],body['thread'],draft['revision'],at,'scheduled',now,''))
        record(app,c,actor,body,doc,draft,'scheduled','owner_confirmed',now)
        return {'email_draft':draft}


def body_for(row):return {'id':row['id'],'thread':row['thread'],'draft_revision':row['revision']}


def validate(app,c,actor,body,doc,draft,now):
    account=app.account(c,actor);state=mail.connection(account);schedule=draft['schedule']
    if not account.get('enabled'):raise ValueError('account_disabled')
    if not state['sendable'] or state['binding']!=schedule['binding'] or state['email']!=schedule['sender']:raise ValueError('authorization_changed')
    if now>schedule['send_at']+900:raise ValueError('schedule_expired')
    if not original(draft):raise ValueError('draft_changed')
    files=gmail_attachments.load(app,c,actor,body,draft.get('attachments',[]))
    return account,state,files


# Bounds per worker cycle. Each item is still claimed durably before its single send.
MAX_SENDS_PER_TICK=20
TICK_BUDGET_SECONDS=120


def tick(app,now=None):
    from guduu_personal.catalog import launch_policy
    if not launch_policy.allowed('services', 'gmail.send'):
        with app.database() as c:suspend_for_release(app,c,now)
        return 0
    fixed=now;started=time.monotonic();count=0
    while count<MAX_SENDS_PER_TICK and time.monotonic()-started<TICK_BUDGET_SECONDS:
        if not send_next(app,time.time() if fixed is None else fixed):break
        count+=1
    return count


def send_next(app,now):
    from guduu_personal.catalog import launch_policy
    if not launch_policy.allowed('services', 'gmail.send'):
        with app.database() as c:suspend_for_release(app,c,now)
        return 0
    work=None
    with app.database() as c:
        rows=c.execute("SELECT * FROM personal_scheduled_writes WHERE state IN ('scheduled','preparing','dispatching') AND send_at<=? ORDER BY send_at LIMIT 50",(now,)).fetchall()
        for row in rows:
            actor=row['actor'];body=body_for(row)
            try:doc,draft=mail.load(app,c,actor,body)
            except Exception:
                c.execute("UPDATE personal_scheduled_writes SET state='blocked',updated=? WHERE actor=? AND id=?",(now,actor,row['id']));continue
            if row['state']=='dispatching':
                if now-row['updated']>=300:record(app,c,actor,body,doc,draft,'uncertain','dispatch_unconfirmed',now)
                continue
            if row['state']=='preparing' and now-row['updated']<300:continue
            try:validate(app,c,actor,body,doc,draft,now)
            except Exception as exc:
                reason=str(exc) if str(exc) in ('account_disabled','authorization_changed','schedule_expired','draft_changed') else 'attachment_unavailable'
                record(app,c,actor,body,doc,draft,'blocked',reason,now);continue
            attempt=uuid.uuid4().hex
            c.execute('UPDATE personal_scheduled_writes SET attempt=? WHERE actor=? AND id=?',(attempt,actor,row['id']))
            record(app,c,actor,body,doc,draft,'preparing','checking_access',now)
            work=actor,body,attempt
            break
    if not work:return 0
    actor,body,attempt=work
    # Token refresh is safe to repeat; no mail POST occurs before the durable claim.
    try:token,_=google.access(app,actor)
    except Exception as exc:
        with app.database() as c:
            row=c.execute('SELECT * FROM personal_scheduled_writes WHERE actor=? AND id=?',(actor,body['id'])).fetchone()
            if row and row['state']=='preparing' and row['attempt']==attempt:
                try:
                    doc,draft=mail.load(app,c,actor,body)
                    # Transient refresh failures (timeouts, 5xx, 429, busy refresh) retry
                    # later; no mail POST has happened. validate() still expires the
                    # schedule after its window and rechecks authorization each time.
                    if google.transient(exc) and mail.connection(app.account(c,actor))['sendable']:
                        record(app,c,actor,body,doc,draft,'preparing','authorization_retry')
                    else:
                        record(app,c,actor,body,doc,draft,'blocked','authorization_unavailable')
                except Exception:pass
        return 1
    with app.database() as c:
        row=c.execute('SELECT * FROM personal_scheduled_writes WHERE actor=? AND id=?',(actor,body['id'])).fetchone()
        if not row or row['state']!='preparing' or row['attempt']!=attempt:return 1
        try:
            doc,draft=mail.load(app,c,actor,body)
            account,state,files=validate(app,c,actor,body,doc,draft,max(now,time.time()))
            message_id='<guduu.'+hashlib.sha256((actor+body['id']+draft['revision']).encode()).hexdigest()+'@app.guduu.co>'
            raw=mail.wire(draft,state['email'],message_id,files)
        except Exception:
            # Retain the source journal even if the source conversation is gone.
            c.execute("UPDATE personal_scheduled_writes SET state='blocked',updated=? WHERE actor=? AND id=?",(time.time(),actor,body['id']))
            try:
                doc,draft=mail.load(app,c,actor,body);record(app,c,actor,body,doc,draft,'blocked','preflight_changed')
            except Exception:pass
            return 1
        draft.update(message_id=message_id,sender=state['email'],sender_key=mail.sender_key(account),connection_binding=state['binding'],confirmed_at=time.time())
        record(app,c,actor,body,doc,draft,'dispatching','dispatch_started')
    # Once dispatching is committed, cancellation must not claim to stop this send.
    try:ident=mail.dispatch(token,raw)
    except Exception:ident=None
    with app.database() as c:
        row=c.execute('SELECT * FROM turns WHERE actor=? AND thread=? AND id=?',(actor,body['thread'],body['id'])).fetchone()
        if not row:return 1
        doc=app.unseal(actor,row['id'],row['document']);draft=doc.get('email_draft',{})
        if draft.get('revision')!=body['draft_revision'] or draft.get('state')=='sent':return 1
        if ident:draft.update(provider_id=ident,verified_at=time.time(),verification='provider_send_receipt')
        record(app,c,actor,body,doc,draft,'sent' if ident else 'uncertain','provider_receipt' if ident else 'dispatch_unconfirmed')
    return 1


def projection(app,c,actor):
    result=[]
    for row in c.execute('SELECT * FROM personal_scheduled_writes WHERE actor=? ORDER BY send_at DESC LIMIT 50',(actor,)):
        try:doc,draft=mail.load(app,c,actor,body_for(row))
        except Exception:continue
        schedule=draft.get('schedule',{})
        result.append({'id':row['id'],'thread':row['thread'],'state':draft['state'],'send_at':row['send_at'],'timezone':schedule.get('timezone','UTC'),'reason':schedule.get('reason',''),'subject':draft['subject'],'schedule_revision':schedule.get('revision',''),'history':schedule.get('history',[])})
    return {'version':1,'items':result}
