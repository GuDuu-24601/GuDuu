# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed operation catalogue for explicitly approved goal plans."""
from dataclasses import dataclass
from typing import Callable
import hashlib
import json
import re
from urllib.parse import quote
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.terminal import cloud_coding
from guduu_personal.channel import channel_identity
from guduu_personal.connectors import google_connection
from guduu_personal.connectors import notion_connection
from guduu_personal.connectors import dropbox_connection
from guduu_personal.connectors import slack_connection
from guduu_personal.connectors import github_connection

CATALOG={
 'runtime.wait':{'fields':{'seconds':4},'predicate':'elapsed','cost':'none','description':'Wait 1 to 1800 seconds on the node before continuing approved dependent steps. Supply seconds as a decimal string.'},
 'calendar.list':{'fields':{},'predicate':'read_ready','cost':'provider_quota','description':'Read upcoming events from the authorized primary calendar'},
 'drive.list':{'fields':{'query':200},'predicate':'read_ready','cost':'provider_quota','description':'Read authorized Drive file metadata matching a literal name'},
 'gmail.read':{'fields':{},'predicate':'read_ready','cost':'provider_quota','description':'Read at most ten unread inbox summaries'},
 'google.youtube':{'fields':{},'predicate':'read_ready','cost':'provider_quota','description':'Read authorized subscriptions'},
 'notion.search':{'fields':{'query':200},'predicate':'read_ready','cost':'provider_quota','description':'Search authorized Notion pages'},
 'notion.page':{'fields':{'page_id':36},'predicate':'read_ready','cost':'provider_quota','description':'Read one authorized Notion page'},
 'dropbox.list':{'fields':{'path':1024},'predicate':'read_ready','cost':'provider_quota','description':'Read folder metadata, not file content'},
 'slack.list':{'fields':{},'predicate':'read_ready','cost':'provider_quota','description':'List authorized conversations'},
 'slack.history':{'fields':{'channel':40},'predicate':'read_ready','cost':'provider_quota','description':'Read authorized channel history'},
 'github.browse':{'fields':{'repository':140,'path':1000},'predicate':'read_ready','cost':'provider_quota','description':'Read an authorized repository directory or bounded text file'},
 'github.search':{'fields':{'repository':140,'query':120},'predicate':'read_ready','cost':'provider_quota','description':'Search code inside one explicitly authorized repository'},
 'mcp.query':{'fields':{'library':160,'query':2000},'predicate':'read_ready','cost':'provider_quota','description':'Query documentation through the configured Context7 adapter'},
 'github.repositories':{'fields':{},'predicate':'read_ready','cost':'provider_quota','description':'Read authorized repository inventory'},
 'cloud.observe':{'fields':{'workspace':32,'job':32},'predicate':'exit_zero','cost':'read_only','description':'Observe one existing cloud command until it exits'},
 'cloud.command':{'fields':{'workspace':32,'command':6000},'predicate':'exit_zero','cost':'existing_cloud_entitlement','description':'Execute this exact command once in an existing authorized cloud workspace'},
}


INPUT_FIELDS = {
    "notion.search": {"query"},
    "notion.page": {"page_id"},
    "slack.history": {"channel"},
    "github.search": {"query", "repository"},
    "github.browse": {"repository"},
    "mcp.query": {"query"},
}

for _name, _fields in INPUT_FIELDS.items():
    CATALOG[_name]["input_fields"] = sorted(_fields)


def valid(v):
    from guduu_personal.catalog import launch_policy
    if type(v) is dict and not launch_policy.allowed("goal_operations", v.get("name")):return False
    if type(v) is not dict or not {'name','arguments','acceptance'}<=set(v)<={'name','arguments','acceptance','inputs'}:return False
    if type(v['name']) is not str or v['name'] not in CATALOG or type(v['arguments']) is not dict:return False
    inputs=v.get('inputs',{})
    if type(inputs) is not dict or ('inputs' in v and not inputs):return False
    if not set(inputs)<=INPUT_FIELDS.get(v['name'],set()):return False
    for field,ref in inputs.items():
        if type(ref) is not dict or set(ref)!={'dependency','path'}:return False
        if type(ref['dependency']) is not int or not 0<=ref['dependency']<20:return False
        if type(ref['path']) is not list or not 1<=len(ref['path'])<=6:return False
        if any(not ((type(k) is str and re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,63}',k)) or (type(k) is int and 0<=k<50)) for k in ref['path']):return False
        if v['arguments'].get(field)!='':return False
    spec=CATALOG[v['name']]
    if v['acceptance'] not in ('review',spec['predicate']) or set(v['arguments'])!=set(spec['fields']):return False
    if any(type(v['arguments'][k]) is not str or len(v['arguments'][k])>size or '\x00' in v['arguments'][k] for k,size in spec['fields'].items()):return False
    if v['name']=='runtime.wait':
        seconds = v['arguments']['seconds']
        return bool(re.fullmatch('[1-9][0-9]{0,3}', seconds)) and int(seconds) <= 1800
    for key in ('workspace','job'):
        if key in v['arguments'] and not re.fullmatch('[a-f0-9]{32}',v['arguments'][key]):return False
    if v['name'] in ('github.browse','github.search') and 'repository' not in inputs and not re.fullmatch(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}',v['arguments']['repository']):return False
    if v['name']=='github.browse':
        try:github_connection.safe_path(v['arguments']['path'])
        except github_connection.Unavailable:return False
    if v['name']=='mcp.query' and any(not v['arguments'][k].strip() for k in ('library','query') if k not in inputs):return False
    if v['name']=='cloud.command' and not v['arguments']['command'].strip():return False
    if v['name']=='notion.page' and 'page_id' not in inputs and not re.fullmatch('[a-f0-9-]{36}',v['arguments']['page_id']):return False
    if v['name']=='slack.history' and 'channel' not in inputs and not re.fullmatch('C[A-Z0-9]{8,30}',v['arguments']['channel']):return False
    return True


def owner_identity(app,actor):
    matches=[r for r in channel_identity.registry() if r.get('kind')=='personal-main-ai' and channel_identity.actor_for(app,r.get('owner',''))==actor]
    if len(matches)!=1:raise ValueError('IDENTITY_REQUIRED')
    return channel_identity.credential(app,actor,matches[0]['owner'])


def private_room(app,actor,room):
    from guduu_personal.goals import goal_matrix_transport
    identity=owner_identity(app,actor)
    with goal_matrix_transport.operation(identity,room), httpx.Client(timeout=8,trust_env=False,follow_redirects=False,headers={'Authorization':'Bearer '+identity['access_token']}) as http:
        events=channel_identity.guard(app,http,room,identity['owner'],identity['user_id'])
    members={e.get('state_key') for e in events if e.get('type')=='m.room.member' and e.get('content',{}).get('membership') in ('join','invite')}
    if members!={identity['owner'],identity['user_id']}:raise ValueError('PRIVATE_PAIR_REQUIRED')
    epoch=hashlib.sha256(json.dumps(sorted((e['state_key'],e.get('event_id','')) for e in events if e.get('type')=='m.room.member'),sort_keys=True).encode()).hexdigest()
    return identity,epoch


@dataclass(frozen=True)
class OfflineReads:
    """Injected only by an isolated process, never from request data."""
    binding: Callable
    read: Callable


def simulation(app):
    adapter = getattr(app, 'offline_goal_connector', None)
    return adapter if isinstance(adapter, OfflineReads) else None


def binding(app,actor,op):
    from guduu_personal.catalog import launch_policy
    launch_policy.require("goal_operations", op.get("name"))
    with app.database() as c:a=app.account(c,actor)
    if not a.get('enabled'):raise ValueError('ACCOUNT_DISABLED')
    offline = simulation(app)
    if offline is not None:
        if CATALOG[op['name']]['predicate'] != 'read_ready':
            raise ValueError('CAPABILITY_CHANGED')
        return 'simulation:' + offline.binding(actor, op)
    name=op['name']
    if name=='runtime.wait':
        return actor
    if name=='mcp.query':
        from guduu_personal.connectors import mcp_connections
        saved=a.get('mcp_connections',{}).get('context7',{})
        if not saved.get('enabled') or not saved.get('key') or not mcp_connections.TOOLS<=set(saved.get('tools',[])):raise ValueError('CONNECTION_REQUIRED')
        return json.dumps({'revision':a.get('mcp_revision',''),'key_digest':hashlib.sha256(saved['key'].encode()).hexdigest()},sort_keys=True)
    if name.startswith('cloud.'):
        row=next((v for v in a.get('coding_workspaces',[]) if v['id']==op['arguments']['workspace']),None)
        if not row:raise ValueError('WORKSPACE_REQUIRED')
        _,epoch=private_room(app,actor,row['room'])
        if row.get('paused_at_event'):raise ValueError('WORKSPACE_PAUSED')
        from guduu_personal.goals import task_lifecycle
        if task_lifecycle.read(app,actor,row['room'])['state']!='active':raise ValueError('TASK_NOT_ACTIVE')
        if name=='cloud.command' and not cloud_coding.entitlement(app,actor):raise ValueError('MAX_MEMBERSHIP_REQUIRED')
        return json.dumps(dict(workspace=row['id'],room=row['room'],commit=row['commit'],epoch=epoch),sort_keys=True)
    module={'gmail':google_connection,'google':google_connection,'calendar':google_connection,'drive':google_connection,'notion':notion_connection,'dropbox':dropbox_connection,'slack':slack_connection,'github':github_connection}[name.split('.')[0]]
    state=module.projection(a)
    if name=='gmail.read':ready=state['gmail_readable']
    elif name=='google.youtube':ready=state['youtube_readable']
    elif name in ('calendar.list','drive.list'):ready=state[name.split('.')[0]+'_readable']
    else:ready=state.get('readable',state.get('status')=='connected')
    if not ready:raise ValueError('CONNECTION_REQUIRED')
    return json.dumps(module.conversation_binding(a) if module is github_connection else module.binding(a),sort_keys=True)


def cloud_result(result,job):
    rows=[v for v in result.get('commands',[]) if v.get('id')==job]
    # The executor returns a command directly after dispatch, a workspace on status.
    if result.get('id')==job and 'exit_code' in result:rows=[result]
    if len(rows)!=1:return {'status':'uncertain','reason':'job_not_observed','job':job}
    value=rows[0];state=value.get('state')
    if state in ('running','pending'):return {'status':'pending','job':job}
    if state=='succeeded' and type(value.get('exit_code')) is int and value['exit_code']==0:
        return {'status':'ready','job':job,'exit_code':0,'output':str(value.get('output',''))[-12000:],'partial':bool(value.get('output_truncated'))}
    return {'status':'failed' if state=='failed' else 'uncertain','job':job,'reason':'command_'+str(state),'exit_code':value.get('exit_code')}


def run(app,actor,op,request_id,expected,poll=False):
    from guduu_personal.catalog import launch_policy
    launch_policy.require("goal_operations", op.get("name"))
    offline = simulation(app)
    if isinstance(expected, str) and expected.startswith('simulation:') and offline is None:
        raise ValueError('CAPABILITY_CHANGED')
    if binding(app,actor,op)!=expected:raise ValueError('CAPABILITY_CHANGED')
    if offline is not None:
        return offline.read(actor, op, request_id, expected)
    name=op['name'];args=op['arguments']
    if name.startswith('cloud.'):
        workspace=args['workspace'];job=args.get('job',request_id)
        if name=='cloud.command' and not poll:
            cloud_coding.rpc(dict(action='command',owner=actor,id=workspace,request=request_id,command=args['command'],grant_end=cloud_coding.entitlement(app,actor)))
        result=cloud_result(cloud_coding.rpc(dict(action='status',owner=actor,id=workspace)),job)
    elif name=='mcp.query':
        from guduu_personal.connectors import mcp_connections
        with app.database() as c:a=app.account(c,actor)
        result=mcp_connections.run(a['mcp_connections']['context7']['key'],args['library'],args['query'])
        result={**result,'status':'ready','partial':bool(result.get('truncated'))}
    elif name in ('github.browse','github.search'):
        with app.database() as c:a=app.account(c,actor)
        access,base,sha=github_connection.authorize(a,args['repository'])
        result=github_connection.contents(access,base,sha,args['path']) if name=='github.browse' else github_connection.search(access,base,args['repository'],args['query'])
        result={**result,'status':'ready','repository':args['repository'],'commit':sha}
    elif name in ('calendar.list','drive.list'):
        from guduu_personal.connectors import google_workspace
        result=google_workspace.read(app,actor,name.split('.')[0],query=args.get('query',''))
    elif name=='gmail.read':result=google_connection.gmail_read(app,actor)
    elif name=='google.youtube':result=google_connection.read(app,actor)
    elif name.startswith('notion.'):
        result=notion_connection.read(app,actor,{'action':'notion_'+('search' if name.endswith('search') else 'page'),**args})
    elif name=='dropbox.list':result=dropbox_connection.read(app,actor,{'action':'dropbox_list','cursor':'',**args,'path':'' if args['path']=='/' else args['path']})
    elif name.startswith('slack.'):
        result=slack_connection.read(app,actor,{'action':'slack_'+('history' if name.endswith('history') else 'list'),'cursor':'',**args})
    else:
        with app.database() as c:a=app.account(c,actor)
        items,partial=github_connection.repositories(a,max_pages=1)
        result={'status':'ready','items':items,'partial':partial}
    if binding(app,actor,op)!=expected:raise ValueError('CAPABILITY_CHANGED')
    return result


def catalogue():
    """Expose only operations released to this process; retain implementation data."""
    from guduu_personal.catalog import launch_policy
    return {name: spec for name, spec in CATALOG.items() if launch_policy.allowed('goal_operations', name)}
