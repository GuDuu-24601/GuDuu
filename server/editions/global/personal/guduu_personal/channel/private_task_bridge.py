# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit private-message handoff to the owner's two-member task channel.

Only the selected human text is shared; never private history, memory or settings.
Matrix transaction IDs and the canonical channel event prevent duplicate execution.
"""
import hashlib
import re
from urllib.parse import quote
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.billing import task_budget
from guduu_personal.billing import free_allowance
from guduu_personal.prompts.composer_suggestions import read_json


def destination(app,actor,http,room):
    if not isinstance(room,str) or not room.startswith('!') or len(room)>255:raise app.Rejected('INVALID_REQUEST')
    who=read_json(app,http,app.MATRIX+'/_matrix/client/v3/account/whoami')['user_id']
    if app.channel_identity.actor_for(app,who)!=actor:raise app.Rejected('FORBIDDEN',403)
    states=read_json(app,http,app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/state')
    values={(s.get('type'),s.get('state_key','')):s for s in states}
    create=values.get(('m.room.create',''),{})
    if create.get('sender')!=who or create.get('content',{}).get('co.guduu.kind')!='personal' or ('m.room.encryption','') in values:raise app.Rejected('TASK_CHANNEL_PRIVATE_REQUIRED',409)
    try:robot=app.channel_identity.credential(app,actor,who)['user_id']
    except app.channel_identity.IdentityUnavailable:raise app.Rejected('TASK_MAIN_AI_NOT_JOINED',409) from None
    try:app.channel_identity.guard(app,http,room,who,robot)
    except app.channel_identity.IdentityUnavailable:raise app.Rejected('TASK_CHANNEL_PRIVATE_REQUIRED',409) from None
    members={key:s['content'].get('membership') for (kind,key),s in values.items() if kind=='m.room.member' and s.get('content',{}).get('membership') in ('join','invite')}
    if members!={who:'join',robot:'join'}:raise app.Rejected('TASK_CHANNEL_PRIVATE_REQUIRED',409)
    return robot


def handoff(app,actor,body):
    if (set(body)!={'action','revision','thread','turn','room','consent'} or body['consent'] is not True
            or not isinstance(body['turn'],str) or not re.fullmatch('[a-f0-9]{32}',body['turn'])):raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        account=app.account(c,actor)
        if not account['enabled'] or account['revision']!=body['revision'] or account['thread']!=body['thread']:raise app.Rejected('CHANGED',409)
        row=c.execute('SELECT * FROM turns WHERE actor=? AND thread=? AND id=?',(actor,body['thread'],body['turn'])).fetchone()
        if not row or row['status'] not in ('succeeded','uncertain'):raise app.Rejected('CHANGED',409)
        doc=app.unseal(actor,row['id'],row['document']);text=doc['text']
        if doc.get('attachments') or not 1<=len(text)<=4000:raise app.Rejected('TASK_TEXT_ONLY',409)
        old=doc.get('task_link')
        route=doc.get('task_route',{})
        permitted=route.get('room') if route.get('kind')=='existing' else doc.get('task_creation',{}).get('room') if route.get('kind')=='new' else None
        if not old and (route.get('state')!='proposed' or permitted!=body['room']):raise app.Rejected('TASK_ROUTE_REQUIRED',409)
        if old and old['room']!=body['room']:raise app.Rejected('CHANGED',409)
        text=doc.get('task_shared_text') or route.get('text') or text
        if type(text)!=str or not 1<=len(text)<=4000:raise app.Rejected('TASK_TEXT_ONLY',409)
    with httpx.Client(timeout=8,trust_env=False,follow_redirects=False,headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
        robot=destination(app,actor,http,body['room'])
        txn=hashlib.sha256(('personal-task:'+actor+':'+body['turn']).encode()).hexdigest()
        content={'msgtype':'m.text','body':text,'co.guduu.personal_task_dispatch.v1':{'version':1,'target':robot,'text':text,'mode':'semantic'}}
        with app.database() as c:
            account=app.account(c,actor)
            if account['revision']!=body['revision'] or account['thread']!=body['thread']:raise app.Rejected('CHANGED',409)
            current=c.execute('SELECT * FROM turns WHERE actor=? AND id=?',(actor,body['turn'])).fetchone()
            doc=app.unseal(actor,current['id'],current['document']);old=doc.get('task_link')
            if old and old['room']!=body['room']:raise app.Rejected('CHANGED',409)
            if task_budget.enabled() and doc.get('task_route',{}).get('followup'):
                from guduu_personal.billing import budget_scopes
                budget_scopes.bind_followup(app,c,actor,body['thread'],body['turn'],body['room'])
            if not old:
                doc['task_phase']='submitting'
                doc['task_shared_text']=text
                doc['task_link']={'room':body['room'],'event':None,'state':'pending'}
                c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(app.seal(actor,body['turn'],doc),actor,body['turn']))
        event=(old or {}).get('event')
        if not event:
            response=http.put(app.MATRIX+'/_matrix/client/v3/rooms/'+quote(body['room'],safe='')+'/send/m.room.message/'+txn,json=content)
            if response.status_code not in (200,201):raise app.Rejected('TASK_HANDOFF_UNKNOWN',503)
            event=response.json().get('event_id')
            if not isinstance(event,str) or not event.startswith('$') or len(event)>255:raise app.Rejected('TASK_HANDOFF_UNKNOWN',503)
        # Canonical message must be readable with unchanged recipients before launch.
        destination(app,actor,http,body['room'])
        with app.database() as c:
            current=c.execute('SELECT * FROM turns WHERE actor=? AND id=?',(actor,body['turn'])).fetchone();doc=app.unseal(actor,current['id'],current['document'])
            doc['task_link']={'room':body['room'],'event':event,'turn_id':hashlib.sha256(event.encode()).hexdigest()[:32],'state':'submitted'}
            c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(app.seal(actor,body['turn'],doc),actor,body['turn']))
        if task_budget.enabled() and free_allowance.primary_budget(app.ROOT,actor):
            from guduu_personal.billing import budget_scopes
            app.stripe_billing.store(app.ROOT).bind_task(actor,budget_scopes.scope('channel',body['room'],event),body['turn'])
        # Only this explicit click attempts submission; reads/polling never dispatch.
        try:
            response=http.post(app.ORIGIN+'/organizations/api/v1/workspace/channel-ai',timeout=300,
                headers={'Origin':app.ORIGIN},json={'room_id':body['room'],'channel':body['room'],'action':'natural','consent':True,'event':event})
            state='linked' if response.status_code==200 else 'unknown'
        except httpx.HTTPError:state='unknown'
    with app.database() as c:
        current=c.execute('SELECT * FROM turns WHERE actor=? AND id=?',(actor,body['turn'])).fetchone();doc=app.unseal(actor,current['id'],current['document'])
        doc['task_link']['state']=state
        doc['task_phase']='submitted' if state=='linked' else 'unconfirmed'
        c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(app.seal(actor,body['turn'],doc),actor,body['turn']))
        return app.snapshot(c,actor)
