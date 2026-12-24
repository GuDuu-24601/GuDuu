# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only task snapshots for the personal chief-of-staff capability."""
import json
import time
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.channel import cooperation_channel
from guduu_personal.catalog import capability_reports


def execution(app, room):
    # Fixed same-site endpoint, authenticating as the current HUMAN. Never use
    # the AI service account or POST, and never include artifacts or credentials.
    url=app.ORIGIN.rstrip('/')+'/organizations/api/v1/workspace/channel-ai'
    try:
        with httpx.Client(timeout=5,trust_env=False,follow_redirects=False) as http:
            with http.stream('GET',url,params={'room_id':room,'channel':room},headers={'Authorization':app.request.headers.get('Authorization','')}) as response:
                if response.status_code!=200:return {'state':'unavailable'}
                body=b''
                for chunk in response.iter_bytes():
                    body+=chunk
                    if len(body)>512000:return {'state':'unavailable'}
                data=json.loads(body)
        if type(data)!=dict or data.get('personal') is not True or 'execution' not in data or type(data.get('models'))!=list:return {'state':'unavailable'}
        value=data.get('execution')
        if value is None:return {'state':'not_started' if data.get('models') else 'not_connected'}
        if value.get('state') not in ('preparing','ready','running','delivered','accepted','uncertain','expired','stopping','stopped','stop_unknown'):return {'state':'unavailable'}
        return {'state':value['state'],'steps':[{'title':str(s.get('title',''))[:200],'state':str(s.get('status',''))[:24]} for s in (value.get('run') or {}).get('steps',[])[:3]],'checked_at':time.time()}
    except (httpx.HTTPError,ValueError,TypeError,AttributeError):return {'state':'unavailable'}


def collect(app,actor,revision):
    sources=[];cursor=None;rooms=[];deadline=time.monotonic()+20;limited=False
    for _ in range(4):
        page=cooperation_channel.overview(app,actor,{'action':'task_overview','revision':revision,'cursor':cursor})['task_overview']
        for item in page['items']:
            if time.monotonic()>deadline:
                limited=True;break
            room=item.get('room_id')
            if not room:continue
            rooms.append(room)
            status=execution(app,room)
            sources.append(capability_reports.source(item['name'],json.dumps({'goal':item['goal'],'lifecycle':item['status'],'execution':status,'checked_at':page['checked_at']},ensure_ascii=False),url='https://matrix.to/#/'+room))
        cursor=page['next_cursor']
        if not cursor or limited:break
    return sources,bool(cursor) or limited,rooms


def authorize(app,actor,rooms):
    """Recheck current human membership before reusing task snapshot contents."""
    if not rooms:return
    from guduu_personal.channel import channel_identity
    with httpx.Client(timeout=5,trust_env=False,follow_redirects=False,
                      headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
        who=http.get(app.MATRIX+'/_matrix/client/v3/account/whoami')
        who.raise_for_status()
        user=who.json().get('user_id','')
        if channel_identity.actor_for(app,user)!=actor:raise app.Rejected('FORBIDDEN',403)
        for room in dict.fromkeys(rooms):channel_identity.guard(app,http,room,user)
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
