# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded Notion append and Dropbox create-only text writes with exact readback."""
import hashlib
import json
import re
import uuid
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.connectors import notion_connection as notion
from guduu_personal.connectors import dropbox_connection as dropbox

class Unavailable(Exception):pass
class Missing(Unavailable):pass


def request(method,url,token,*,data=None,content=None,argument=None):
    from guduu_personal.catalog import launch_policy
    provider = 'notion' if url.startswith('https://api.notion.com/') else 'dropbox'
    if not launch_policy.allowed('connectors', provider):raise Unavailable(launch_policy.ERROR)
    allowed=(method=='GET' and re.fullmatch(r'https://api.notion.com/v1/(pages|blocks)/[a-f0-9-]{36}',url)
             or method=='PATCH' and re.fullmatch(r'https://api.notion.com/v1/blocks/[a-f0-9-]{36}/children',url)
             or method=='POST' and url in ('https://api.dropboxapi.com/2/files/get_metadata','https://content.dropboxapi.com/2/files/upload'))
    if not allowed:raise Unavailable('ENDPOINT')
    headers={'Authorization':'Bearer '+token};kwargs={}
    if 'api.notion.com' in url:headers['Notion-Version']='2026-03-11'
    if content is not None:
        headers.update({'Content-Type':'application/octet-stream','Dropbox-API-Arg':json.dumps(argument,ensure_ascii=True)});kwargs['content']=content
    else:kwargs['json']=data
    try:
        with httpx.Client(timeout=12,follow_redirects=False,trust_env=False) as client:
            with client.stream(method,url,headers=headers,**kwargs) as response:
                raw=bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw)>1048576:raise Unavailable('RESPONSE_LIMIT')
                value=json.loads(raw)
                if response.status_code!=200:
                    if url.endswith('/get_metadata') and response.status_code==409 and value.get('error',{}).get('.tag')=='path' and value['error'].get('path',{}).get('.tag')=='not_found':raise Missing('NOT_FOUND')
                    raise Unavailable('PROVIDER_PERMISSION_OR_REQUEST_FAILED')
                if type(value) is not dict:raise Unavailable('RESPONSE')
                return value
    except (httpx.HTTPError,ValueError):raise Unavailable('PROVIDER_UNAVAILABLE') from None


def credentials(app,actor,provider,expected=None):
    module=notion if provider=='notion' else dropbox
    access,generation=module.access(app,actor)
    with app.database() as c:
        account=app.account(c,actor);g=account.get(provider+'_connection',{})
        bound=module.binding(account)
        if not bound or bound!=generation or expected is not None and bound!=expected:raise Unavailable('CONNECTION_CHANGED')
        identity=g.get('workspace_id' if provider=='notion' else 'account_id','')
        if not identity:raise Unavailable('IDENTITY')
        if provider=='dropbox' and 'files.content.write' not in g.get('scopes','').split():raise Unavailable('DROPBOX_WRITE_PERMISSION_REQUIRED')
    if app.identify()!=actor:raise app.Rejected('LOGIN_REQUIRED',401)
    return access,bound,identity


def content(payload,keys,limit):
    if type(payload) is not dict or set(payload)!=keys:raise ValueError('INVALID_WRITE')
    text=payload.get('text')
    if type(text) is not str or not text.strip() or len(text)>limit or '\x00' in text:raise ValueError('INVALID_TEXT')


class NotionAppend:
    OPERATION='notion.append'
    @staticmethod
    def validate(payload):
        content(payload,{'page','text'},2000)
        if type(payload['page']) is not str or not re.fullmatch('[a-f0-9-]{36}',payload['page']) or str(uuid.UUID(payload['page']))!=payload['page']:raise ValueError('INVALID_PAGE')
        return dict(payload)
    @staticmethod
    def binding(account):return notion.binding(account)
    @staticmethod
    def preflight(app,actor,payload):
        p=NotionAppend.validate(payload);token,bound,identity=credentials(app,actor,'notion')
        page=request('GET','https://api.notion.com/v1/pages/'+p['page'],token)
        if page.get('id')!=p['page'] or page.get('object')!='page' or page.get('archived') or page.get('in_trash'):raise Unavailable('PAGE_UNAVAILABLE')
        title=''.join(v.get('plain_text',v.get('text',{}).get('content','')) for prop in page.get('properties',{}).values() if prop.get('type')=='title' for v in prop.get('title',[]))[:500]
        credentials(app,actor,'notion',bound)
        return {'page':p['page'],'title':title,'workspace_id':identity,'text':p['text'],'insert_permission':'provider_checked_on_confirm'},bound
    @staticmethod
    def dispatch(app,actor,data):
        preview,bound=NotionAppend.preflight(app,actor,data['payload'])
        if preview!=data['preview'] or bound!=data['binding']:raise Unavailable('PAGE_CHANGED')
        token,_,_=credentials(app,actor,'notion',bound);p=data['payload']
        value=request('PATCH','https://api.notion.com/v1/blocks/'+p['page']+'/children',token,data={'children':[{'object':'block','type':'paragraph','paragraph':{'rich_text':[{'type':'text','text':{'content':p['text']}}]}}]})
        rows=value.get('results',[])
        if len(rows)!=1 or not NotionAppend.matches(rows[0],data):raise Unavailable('APPEND_UNCONFIRMED')
        return {'id':rows[0]['id']}
    @staticmethod
    def matches(block,data):
        return (type(block) is dict and type(block.get('id')) is str and re.fullmatch('[a-f0-9-]{36}',block['id'])
                and block.get('type')=='paragraph' and not block.get('archived') and not block.get('in_trash')
                and block.get('parent',{}).get('page_id')==data['payload']['page']
                and ''.join(v.get('plain_text',v.get('text',{}).get('content','')) for v in block.get('paragraph',{}).get('rich_text',[]))==data['payload']['text'])
    @staticmethod
    def readback(app,actor,data):
        token,bound,identity=credentials(app,actor,'notion',data['binding']);ident=(data.get('remote') or {}).get('id')
        if type(ident) is not str or not re.fullmatch('[a-f0-9-]{36}',ident):return None
        if identity!=data['preview']['workspace_id']:return None
        block=request('GET','https://api.notion.com/v1/blocks/'+ident,token)
        credentials(app,actor,'notion',bound)
        if block.get('id')!=ident or not NotionAppend.matches(block,data):return None
        return {'provider':'notion','page':data['payload']['page'],'block':ident,'verification':'provider_block_readback'}


class DropboxCreate:
    OPERATION='dropbox.create_text'
    @staticmethod
    def validate(payload):
        content(payload,{'path','text'},10000)
        path=payload.get('path')
        if type(path) is not str or not 1<len(path)<=500 or not path.startswith('/') or path.endswith('/') or any(ord(v)<32 for v in path) or any(v in path for v in ('\\','//',':')) or any(v in ('.','..','') for v in path[1:].split('/')) or not path.lower().endswith(('.txt','.md','.csv','.json')):raise ValueError('INVALID_PATH')
        return dict(payload)
    @staticmethod
    def binding(account):
        if 'files.content.write' not in account.get('dropbox_connection',{}).get('scopes','').split():return ''
        return dropbox.binding(account)
    @staticmethod
    def metadata(token,path):return request('POST','https://api.dropboxapi.com/2/files/get_metadata',token,data={'path':path,'include_deleted':False})
    @staticmethod
    def preflight(app,actor,payload):
        p=DropboxCreate.validate(payload);token,bound,identity=credentials(app,actor,'dropbox')
        parent=p['path'].rsplit('/',1)[0]
        if parent:
            folder=DropboxCreate.metadata(token,parent)
            if folder.get('.tag')!='folder' or folder.get('path_lower')!=parent.lower():raise Unavailable('PARENT_UNAVAILABLE')
        try:DropboxCreate.metadata(token,p['path'])
        except Missing:pass
        else:raise Unavailable('TARGET_EXISTS_NO_OVERWRITE')
        credentials(app,actor,'dropbox',bound)
        return {'path':p['path'],'account_id':identity,'text':p['text'],'mode':'create_only','bytes':len(p['text'].encode())},bound
    @staticmethod
    def content_hash(text):return hashlib.sha256(hashlib.sha256(text.encode()).digest()).hexdigest()
    @staticmethod
    def matches(value,data):
        p=data['payload']
        return (value.get('.tag','file')=='file' and type(value.get('id')) is str and value['id'].startswith('id:')
                and type(value.get('rev')) is str and bool(value['rev']) and value.get('path_lower')==p['path'].lower()
                and value.get('size')==len(p['text'].encode()) and value.get('content_hash')==DropboxCreate.content_hash(p['text']))
    @staticmethod
    def dispatch(app,actor,data):
        preview,bound=DropboxCreate.preflight(app,actor,data['payload'])
        if preview!=data['preview'] or bound!=data['binding']:raise Unavailable('TARGET_CHANGED')
        token,_,_=credentials(app,actor,'dropbox',bound);p=data['payload']
        value=request('POST','https://content.dropboxapi.com/2/files/upload',token,content=p['text'].encode(),argument={'path':p['path'],'mode':'add','autorename':False,'strict_conflict':True,'mute':True,'content_hash':DropboxCreate.content_hash(p['text'])})
        if not DropboxCreate.matches(value,data):raise Unavailable('CREATE_UNCONFIRMED')
        return {'id':value['id'],'rev':value['rev']}
    @staticmethod
    def readback(app,actor,data):
        token,bound,identity=credentials(app,actor,'dropbox',data['binding']);remote=data.get('remote') or {}
        if type(remote.get('id')) is not str or not remote['id'].startswith('id:'):return None
        if identity!=data['preview']['account_id']:return None
        value=DropboxCreate.metadata(token,remote['id']);credentials(app,actor,'dropbox',bound)
        if value.get('id')!=remote['id'] or value.get('rev')!=remote.get('rev') or not DropboxCreate.matches(value,data):return None
        return {'provider':'dropbox','id':remote['id'],'rev':remote['rev'],'path':data['payload']['path'],'verification':'provider_content_hash_readback'}
