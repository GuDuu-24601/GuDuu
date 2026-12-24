# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Actor-bound cloud workspaces; GitHub credentials never enter the executor."""
import base64
import json
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import quote,urlsplit
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.connectors import github_connection as github
from guduu_personal.billing import stripe_billing
from guduu_personal.channel.private_task_bridge import destination
from guduu_personal.prompts.composer_suggestions import read_json

class CodingError(ValueError):pass


def model_commands(commands):
    """Newest result first; clipping is explicit and full logs stay in owner UI."""
    result=[]
    for index, job in enumerate(reversed(commands[-3:])):
        output=job.get('output','');command=job.get('command','')
        limit=1400 if index==0 else 200
        row={key:value for key,value in job.items() if key not in {'command','output','output_truncated'}}
        row.update(command=command[:160],command_truncated=len(command)>160,
                   output=output[-limit:],output_characters=len(output),
                   output_truncated=bool(job.get('output_truncated')) or len(output)>limit)
        result.append(row)
    return result

def test_access_until(actor):
    """Operator-only, expiring coding access; never alters a paid subscription."""
    path=os.environ.get('PERSONAL_CODING_TEST_GRANTS','')
    if not path:return 0
    try:
        raw=Path(path).read_bytes()
        if len(raw)>8192:return 0
        value=json.loads(raw)
        if type(value)!=dict or value.get('version')!=1 or value.get('scope')!='cloud_coding':return 0
        grants=value.get('grants');now=int(time.time())
        if type(grants)!=list or len(grants)>16:return 0
        matches=[g for g in grants if type(g)==dict and g.get('actor')==actor]
        if len(matches)!=1:return 0
        grant=matches[0];start,end=grant.get('starts'),grant.get('ends')
        if grant.get('enabled') is not True or type(start)!=int or type(end)!=int or not start<=now<end or not 0<end-start<=7*86400:return 0
        return end
    except (OSError,ValueError,TypeError):return 0

def entitlement(app,actor):
    db=stripe_billing.store(app.ROOT)
    with db.tx() as c:
        period=db.current(c,actor)
        # Internal pro is the displayed Max plan, starter is the displayed Pro.
        return max(period['ends'] if period and period['plan'] in ('pro','ultra','founder') else 0,test_access_until(actor))

def rpc(value):
    from guduu_personal.catalog import launch_policy
    launch_policy.require("capabilities", "cloud.command")
    socket=os.environ.get('PERSONAL_CODING_SOCKET','')
    if os.environ.get('PERSONAL_CLOUD_CODING')!='1' or not socket:raise CodingError('EXECUTION_NOT_CONNECTED')
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=socket),timeout=65,trust_env=False) as client:
            response=client.post('http://localhost/rpc',json=value)
            if response.status_code!=200:raise CodingError('EXECUTION_CONNECTION_UNCERTAIN')
            data=response.json()
            if data.get('error'):raise CodingError(data['error'])
            return data['result']
    except (httpx.HTTPError,ValueError,KeyError) as error:
        if isinstance(error,CodingError):raise
        raise CodingError('EXECUTION_CONNECTION_UNCERTAIN') from None

def connection(app,actor,room):
    with httpx.Client(timeout=8,trust_env=False,follow_redirects=False,headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
        destination(app,actor,http,room)

def archive(account,repo,commit):
    access,base,_=github.authorize(account,repo)
    # Inspect the authenticated redirect, then fetch only the fixed GitHub archive
    # host without forwarding the credential to a different host.
    with httpx.Client(timeout=40,trust_env=False,follow_redirects=False) as client:
        response=client.get('https://api.github.com'+base+'/zipball/'+commit,headers={'Authorization':'Bearer '+access,'Accept':'application/vnd.github+json'})
        location=response.headers.get('Location','');url=urlsplit(location)
        if response.status_code!=302 or url.scheme!='https' or url.hostname!='codeload.github.com' or url.username or url.password or url.port not in (None,443):raise CodingError('REPOSITORY_DOWNLOAD_UNAVAILABLE')
        raw=bytearray()
        with client.stream('GET',location) as stream:
            if stream.status_code!=200:raise CodingError('REPOSITORY_DOWNLOAD_UNAVAILABLE')
            for block in stream.iter_bytes():
                raw.extend(block)
                if len(raw)>64*1024*1024:raise CodingError('REPOSITORY_SIZE_LIMIT')
    return base64.b64encode(raw).decode()

def channels(app,actor):
    result=[]
    with httpx.Client(timeout=5,trust_env=False,follow_redirects=False,headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
        rooms=read_json(app,http,app.MATRIX+'/_matrix/client/v3/joined_rooms')['joined_rooms']
        if len(rooms)>80:raise CodingError('CHANNEL_LIST_LIMIT')
        deadline=time.monotonic()+30
        for room in rooms:
            if time.monotonic()>deadline:raise CodingError('CHANNEL_LIST_UNAVAILABLE')
            try:destination(app,actor,http,room)
            except app.Rejected as error:
                if error.code in ('TASK_CHANNEL_PRIVATE_REQUIRED','TASK_MAIN_AI_NOT_JOINED'):continue
                raise
            state=read_json(app,http,app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/state/m.room.name')
            result.append(dict(id=room,name=state.get('name',room)))
    return result

def handle(app,actor,body):
    action=body.get('action')
    allowed={'coding_overview':set(),'coding_create':{'room','request','consent'},'coding_status':{'id'},'coding_resume':{'id'},'coding_stop':{'id'},'coding_command':{'id','request','command'},'coding_export':{'id'},'coding_tool':{'room','request','name','arguments','event'},'coding_download':{'id'},'coding_publish':{'id','request','sha256','consent'}}
    if action not in allowed or (set(body)!={'action','revision'}|allowed[action] and not (action=='coding_overview' and set(body)=={'action','revision','room'})):raise app.Rejected('INVALID_REQUEST')
    with app.database() as c:
        a=app.account(c,actor)
        if action!='coding_tool' and a['revision']!=body['revision']:raise app.Rejected('CHANGED',409)
        rows=a.get('coding_workspaces',[])
    try:
        grant_end=entitlement(app,actor);eligible=bool(grant_end)
        if action=='coding_overview' and 'room' in body:
            if type(body['room'])!=str or not 1<=len(body['room'])<=512:raise CodingError('INVALID_REQUEST')
            connection(app,actor,body['room'])
            return dict(eligible=eligible,test_access_until=test_access_until(actor),connected=os.environ.get('PERSONAL_CLOUD_CODING')=='1',repository=a.get('github_connection',{}).get('selected',''),workspaces=[r for r in rows if r['room']==body['room']],channels=[{'id':body['room'],'name':body['room']}])
        if action=='coding_overview':
            return dict(eligible=eligible,test_access_until=test_access_until(actor),connected=os.environ.get('PERSONAL_CLOUD_CODING')=='1',repository=a.get('github_connection',{}).get('selected',''),workspaces=rows,channels=channels(app,actor) if eligible else [])
        if action=='coding_create':
            if not eligible:raise CodingError('MAX_MEMBERSHIP_REQUIRED')
            if body['consent'] is not True or not re.fullmatch('[a-f0-9]{32}',body['request']):raise CodingError('INVALID_REQUEST')
            connection(app,actor,body['room']);repo=a.get('github_connection',{}).get('selected','')
            _,_,commit=github.authorize(a,repo)
            with app.database() as c:
                latest=app.account(c,actor);items=latest.setdefault('coding_workspaces',[])
                row=next((r for r in items if r['request']==body['request']),None)
                if row:
                    if row['room']!=body['room']:raise CodingError('REQUEST_CONFLICT')
                else:
                    if len(items)>=2:raise CodingError('WORKSPACE_STORAGE_LIMIT')
                    if any(r['room']==body['room'] for r in items):raise CodingError('CHANNEL_WORKSPACE_EXISTS')
                    row=dict(id=uuid.uuid4().hex,request=body['request'],room=body['room'],repository=repo,commit=commit,created=int(time.time()),state='preparing')
                    items.append(row);app.save(c,actor,latest)
            # Retrying a recorded request consults status only, never creates twice.
            if row.get('dispatched'):return rpc(dict(action='status',owner=actor,id=row['id']))
            payload=archive(a,row['repository'],row['commit'])
            connection(app,actor,row['room'])
            with app.database() as c:current=app.account(c,actor)
            if current.get('github_connection',{}).get('revision')!=a.get('github_connection',{}).get('revision'):raise CodingError('GITHUB_CONNECTION_CHANGED')
            github.authorize(current,row['repository'])
            with app.database() as c:
                latest=app.account(c,actor);record=next(r for r in latest['coding_workspaces'] if r['id']==row['id'])
                if record.get('dispatched'):raise CodingError('CREATION_ALREADY_SUBMITTED')
                record['dispatched']=True;app.save(c,actor,latest)
            return rpc(dict(action='create',owner=actor,id=row['id'],repository=row['repository'],commit=row['commit'],archive=payload,grant_end=grant_end))
        if action=='coding_tool':
            row=next((r for r in rows if r['room']==body['room']),None)
        else:row=next((r for r in rows if r['id']==body['id']),None)
        if not row:raise CodingError('WORKSPACE_REQUIRED')
        # Stop/read saved owner output remain available after membership expiry.
        if action not in ('coding_stop','coding_status','coding_export','coding_download') and not (action=='coding_tool' and body.get('name') in ('guduu.coding.stop','guduu.coding.status')) and not eligible:raise CodingError('MAX_MEMBERSHIP_REQUIRED')
        connection(app,actor,row['room'])
        if action in ('coding_resume','coding_command') or (action=='coding_tool' and body['name'] in ('guduu.coding.terminal','guduu.coding.resume')):
            from guduu_personal.goals import task_lifecycle
            if task_lifecycle.read(app,actor,row['room'])['state']!='active':raise CodingError('TASK_NOT_ACTIVE')
        if action=='coding_tool' and body['name'] in ('guduu.coding.terminal','guduu.coding.resume'):
            event=latest_event(app,actor,row['room'])
            if not event or body['event']!=event:raise CodingError('TASK_CONTEXT_CHANGED')
            if row.get('paused_at_event')==event:raise CodingError('WORKSPACE_PAUSED')
        if action=='coding_stop' or (action=='coding_tool' and body['name']=='guduu.coding.stop' and not body['event']):
            event=latest_event(app,actor,row['room'])
            with app.database() as c:
                latest=app.account(c,actor);saved=next(r for r in latest['coding_workspaces'] if r['id']==row['id'])
                saved['paused_at_event']=event;app.save(c,actor,latest)
        if action=='coding_resume':
            with app.database() as c:
                latest=app.account(c,actor);saved=next(r for r in latest['coding_workspaces'] if r['id']==row['id'])
                saved.pop('paused_at_event',None);app.save(c,actor,latest)
        request=dict(owner=actor,id=row['id'],grant_end=grant_end)
        if action=='coding_tool':
            name,args=body['name'],body['arguments']
            if type(args)!=dict:raise CodingError('INVALID_REQUEST')
            if name=='guduu.coding.status' and not args:request['action']='status'
            elif name=='guduu.coding.terminal' and set(args)=={'command'}:
                request.update(action='command',command=args['command'],request=body['request'])
            elif name=='guduu.coding.resume' and not args:request['action']='resume'
            elif name=='guduu.coding.stop' and not args:request['action']='stop'
            else:raise CodingError('UNKNOWN_TOOL')
        else:
            request['action']=action.removeprefix('coding_')
            if action=='coding_command':request.update(command=body['command'],request=body['request'])
            if action in ('coding_download','coding_publish'):request['action']='export'
        result=rpc(request)
        if action=='coding_publish':
            from guduu_personal.terminal import cloud_coding_publish
            return cloud_coding_publish.publish(app,actor,a,row,body,result)
        if action=='coding_download':
            import io,zipfile
            stream=io.BytesIO()
            with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_DEFLATED) as bundle:
                for path,value in result['files'].items():bundle.writestr('changes/'+path,base64.b64decode(value['content']))
                bundle.writestr('manifest.json',json.dumps(dict(repository=row['repository'],base=result['base'],sha256=result['sha256'],deleted=result['deleted']),ensure_ascii=False))
                bundle.writestr('changes.patch',result.get('patch',''))
            raw=stream.getvalue()
            if len(raw)>15000000:raise CodingError('EXPORT_LIMIT')
            return dict(name='GuDuu-code-'+row['id'][:8]+'.zip',content=base64.b64encode(raw).decode())
        if action=='coding_export':
            return dict(base=result['base'],sha256=result['sha256'],patch=result.get('patch',''),files=[dict(path=p,sha256=f['sha256']) for p,f in result['files'].items()],deleted=result['deleted'])
        if action=='coding_tool':
            # Tool/model payloads are bounded; full logs remain in the owner view.
            if 'commands' in result:
                result['commands']=model_commands(result['commands'])
            return result
        return result
    except (CodingError,github.Unavailable) as error:
        return {'error':str(error)}


def stop_room(app,actor,room):
    with app.database() as c:rows=app.account(c,actor).get('coding_workspaces',[])
    for row in rows:
        if row['room']==room:
            try:return rpc(dict(action='stop',owner=actor,id=row['id']))
            except CodingError:return {'state':'uncertain'}
    return None


def latest_event(app,actor,room):
    with httpx.Client(timeout=8,trust_env=False,follow_redirects=False,headers={'Authorization':app.request.headers.get('Authorization','')}) as http:
        who=read_json(app,http,app.MATRIX+'/_matrix/client/v3/account/whoami')['user_id']
        if app.channel_identity.actor_for(app,who)!=actor:raise CodingError('FORBIDDEN')
        events=read_json(app,http,app.MATRIX+'/_matrix/client/v3/rooms/'+quote(room,safe='')+'/messages?dir=b&limit=30').get('chunk',[])
        return next((e.get('event_id','') for e in events if e.get('type')=='m.room.message' and e.get('sender')==who),'')
