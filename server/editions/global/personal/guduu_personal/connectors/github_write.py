# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Confirmed issue creation in one selected GitHub App repository.

Only an exact successful creation response supplies a readback identity. A lost
response cannot be recovered by guessing from matching issue text or timestamps.
"""
import json
import re
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.connectors import connector_write_journal as journal
from guduu_personal.connectors import github_connection as github

OPERATION='github.issue'


def validate(payload):
    if type(payload) is not dict or set(payload)!={'repository','title','text'}:raise ValueError('INVALID_WRITE')
    if type(payload['repository']) is not str or not re.fullmatch(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}',payload['repository']):raise ValueError('INVALID_REPOSITORY')
    for field,limit in (('title',256),('text',10000)):
        if type(payload[field]) is not str or not payload[field].strip() or len(payload[field])>limit or '\x00' in payload[field]:raise ValueError('INVALID_TEXT')
    return dict(payload)


def binding(account):
    g=account.get('github_connection',{})
    if github.projection(account)['status']!='connected' or not g.get('selected') or not g.get('revision'):return ''
    return {'revision':g['revision'],'repository':g['selected'],'user':g.get('user_id'),'client':g.get('client')}


def credentials(app,actor,expected=None):
    github.renew(app,actor)
    with app.database() as c:
        a=app.account(c,actor);bound=binding(a);g=a.get('github_connection',{})
        if not bound or (expected is not None and bound!=expected):raise app.Rejected('WRITE_CONNECTION_CHANGED',409)
        access=github.token(a);user=g.get('user_id');login=g.get('login')
    if type(user) is not int or user<=0 or type(login) is not str:raise github.Unavailable('GITHUB_IDENTITY_UNAVAILABLE')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    return access,bound,user,login


def destination(access,repository):
    slug=github.app_slug()
    if not slug:raise github.Unavailable('GITHUB_APP_UNAVAILABLE')
    installs=github.call('GET','/user/installations?per_page=100',token=access)
    found=None
    for install in installs.get('installations',[])[:20]:
        if install.get('app_slug')!=slug or install.get('suspended_at') or install.get('permissions',{}).get('issues')!='write':continue
        ident=install.get('id')
        if type(ident) is not int or ident<=0:continue
        for page in range(1,11):
            rows=github.call('GET',f'/user/installations/{ident}/repositories?per_page=100&page={page}',token=access)
            found=next((r for r in rows.get('repositories',[]) if r.get('full_name','').lower()==repository.lower()),None)
            if found or page*100>=rows.get('total_count',0):break
        if found:break
    if not found:raise github.Unavailable('GITHUB_ISSUES_WRITE_PERMISSION_REQUIRED')
    meta=github.call('GET','/repos/'+repository,token=access)
    if (meta.get('id')!=found.get('id') or type(meta.get('id')) is not int or meta['id']<=0
            or meta.get('full_name','').lower()!=repository.lower() or meta.get('archived')
            or meta.get('disabled') or meta.get('has_issues') is not True):raise github.Unavailable('GITHUB_REPOSITORY_UNAVAILABLE')
    return {'repository_id':meta['id'],'repository':meta['full_name'],'private':bool(meta.get('private'))}


def preflight(app,actor,payload):
    p=validate(payload);access,bound,user,login=credentials(app,actor)
    if bound['repository'].lower()!=p['repository'].lower():raise github.Unavailable('GITHUB_SELECT_REPOSITORY_FIRST')
    target=destination(access,p['repository']);credentials(app,actor,bound)
    return {**target,'sender_id':user,'sender_login':login,'title':p['title'],'text':p['text']},bound


def create_issue(access,repository,title,text):
    from guduu_personal.catalog import launch_policy
    if not launch_policy.allowed('connectors', 'github'):raise github.Unavailable(launch_policy.ERROR)
    # Fixed operation and endpoint, no URL, labels, assignees or arbitrary payload.
    if not re.fullmatch(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}',repository):raise github.Unavailable('GITHUB_REPOSITORY_UNAVAILABLE')
    try:
        with httpx.Client(timeout=12,trust_env=False,follow_redirects=False) as client:
            with client.stream('POST','https://api.github.com/repos/'+repository+'/issues',
                    headers={'Authorization':'Bearer '+access,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'GuDuu-personal-connection'},
                    json={'title':title,'body':text}) as response:
                if response.status_code!=201:raise github.Unavailable('GITHUB_WRITE_UNCONFIRMED')
                chunks=[];size=0
                for chunk in response.iter_bytes():
                    size+=len(chunk)
                    if size>2000000:raise github.Unavailable('GITHUB_WRITE_UNCONFIRMED')
                    chunks.append(chunk)
                value=json.loads(b''.join(chunks))
                if type(value) is not dict:raise ValueError()
                return value
    except github.Unavailable:raise
    except Exception:raise github.Unavailable('GITHUB_WRITE_UNCONFIRMED') from None


def matches(value,data,user):
    p=data['payload']
    return (type(value) is dict and 'pull_request' not in value and value.get('title')==p['title']
            and value.get('body')==p['text'] and value.get('user',{}).get('id')==user
            and value.get('repository_url')=='https://api.github.com/repos/'+data['preview']['repository']
            and type(value.get('id')) is int and value['id']>0
            and type(value.get('number')) is int and value['number']>0)


def dispatch(app,actor,data):
    with journal.before_write():
        preview,bound=preflight(app,actor,data['payload'])
        if preview!=data['preview'] or bound!=data['binding']:raise github.Unavailable('GITHUB_TARGET_CHANGED')
        access,_,user,_=credentials(app,actor,bound);p=data['payload']
    result=create_issue(access,p['repository'],p['title'],p['text'])
    if not matches(result,data,user):raise github.Unavailable('GITHUB_WRITE_UNCONFIRMED')
    return {'id':result['id'],'number':result['number']}


def readback(app,actor,data):
    access,bound,user,_=credentials(app,actor,data['binding']);remote=data.get('remote') or {}
    if type(remote.get('number')) is not int or remote['number']<=0:return None
    target=destination(access,data['payload']['repository'])
    if target['repository_id']!=data['preview']['repository_id']:return None
    result=github.call('GET','/repos/'+data['payload']['repository']+'/issues/'+str(remote['number']),token=access)
    credentials(app,actor,bound)
    if not matches(result,data,user) or result['id']!=remote['id'] or result['number']!=remote['number']:return None
    return {'provider':'github','repository':target['repository'],'id':result['id'],'number':result['number'],
            'verification':'provider_issue_readback','recipient_read':False}
