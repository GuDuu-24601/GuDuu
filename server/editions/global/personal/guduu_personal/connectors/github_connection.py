# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Personal GitHub App device authorization and bounded read-only repository access.

Credentials live only in the actor-bound encrypted account document. No installation
keys, organization connection, arbitrary URLs, scripts or background polling.
"""
import base64
import copy
import json
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urlencode
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.connectors import connector_runtime, read_diagnostics
from guduu_personal.execution import execution_trace as _trace

class Unavailable(Exception):
    pass

class ResponseTooLarge(Unavailable):
    pass


def configuration():
    """Read operator configuration without embedding an operator's app in source."""
    path=Path(os.environ.get('PERSONAL_GITHUB_CONFIG','/platform/github-connector.json'))
    path=connector_runtime.path('github',path)
    try:
        if path.is_symlink() or path.stat().st_mode & 0o077:return {}
        value=json.loads(path.read_text())
        return value if isinstance(value,dict) and value.get('enabled') is True else {}
    except (OSError,ValueError):return {}


def client_id():
    if connector_runtime.ROOT and (connector_runtime.ROOT/'github.json').exists():return configuration().get('client_id','')
    value=os.environ.get('PERSONAL_GITHUB_CLIENT_ID',configuration().get('client_id',''))
    if not isinstance(value,str):return ''
    return value if re.fullmatch(r'[A-Za-z0-9_.-]{10,100}',value) else ''


def renewable(g, now=None):
    now=time.time() if now is None else now
    return bool(g.get('refresh_token')) and g.get('refresh_expires',0)>now and g.get('client')==client_id() and not g.get('refresh_failed')


def token_pair(value, now, *, require_refresh=False):
    """Validate the complete rotation before replacing either credential."""
    if not isinstance(value,dict):raise ValueError('Invalid credential response')
    token=value.get('access_token','');expires=value.get('expires_in',28800)
    if not isinstance(token,str) or not re.fullmatch(r'ghu_[A-Za-z0-9_]{1,1000}',token) or type(expires)!=int or not 1<=expires<=28800:
        raise ValueError('Invalid access credential')
    result={'token':token,'expires':now+expires}
    if require_refresh or 'refresh_token' in value or 'refresh_token_expires_in' in value:
        refresh=value.get('refresh_token','');lifetime=value.get('refresh_token_expires_in')
        if not isinstance(refresh,str) or not re.fullmatch(r'ghr_[A-Za-z0-9_]{1,1000}',refresh) or type(lifetime)!=int or not 1<=lifetime<=15897600:
            raise ValueError('Invalid renewal credential')
        result.update(refresh_token=refresh,refresh_expires=now+lifetime)
    return result


@_trace.timed("github_renewal")
def renew(api, actor):
    """On authenticated use, rotate near expiry without holding the database lock.

    A durable single-use claim prevents concurrent requests/processes from spending
    the same refresh token twice. Unknown outcomes are never replayed after restart.
    Disconnect/reconnect wins over a late reply; ordinary rotation preserves the
    connection revision, repository choice and all existing scoped grants.
    """
    now=time.time()
    with api.database() as c:
        a=api.account(c,actor);g=a.get('github_connection',{})
        if g.get('refresh_attempt'):
            if now-g.get('refresh_started',0)>60:
                g['refresh_failed']=True;g['revision']=uuid.uuid4().hex;g.pop('refresh_attempt',None)
                api.save(c,actor,a)
            return
        if not renewable(g,now) or g.get('expires',0)>now+300:return
        claim=uuid.uuid4().hex;revision=g.get('revision','')
        refresh=g['refresh_token'];client=g['client']
        g.update(refresh_attempt=claim,refresh_started=now)
        api.save(c,actor,a)
    replacement=None
    try:
        value=call('POST','/login/oauth/access_token',data={
            'client_id':client,'grant_type':'refresh_token','refresh_token':refresh})
        replacement=token_pair(value,now,require_refresh=True)
        if replacement['refresh_token']==refresh:replacement=None
    except (Unavailable,ValueError,KeyError,TypeError):
        # The remote token may have been spent even when no response arrived.
        pass
    with api.database() as c:
        a=api.account(c,actor);g=a.get('github_connection',{})
        if g.get('revision','')!=revision or g.get('refresh_attempt')!=claim:return
        g.pop('refresh_attempt',None);g.pop('refresh_started',None)
        if replacement and client_id()==client:
            g.update(replacement);g.pop('refresh_failed',None)
        else:g.update(refresh_failed=True,revision=uuid.uuid4().hex)
        api.save(c,actor,a)


def app_slug():
    """The one GitHub App slug for projection, repository listing and writes.

    The environment overrides the operator configuration; invalid values resolve
    to '' so no installation matches.
    """
    slug=os.environ.get('PERSONAL_GITHUB_APP_SLUG',configuration().get('app_slug',''))
    return slug if isinstance(slug,str) and re.fullmatch('[a-z0-9-]{1,100}',slug) else ''


def projection(a):
    g=a.get('github_connection',{});pending=g.get('pending',{})
    slug=app_slug()
    installation='https://github.com/apps/'+slug if slug else ''
    now=time.time();connected=bool(g.get('token')) and g.get('client',client_id())==client_id() and not g.get('refresh_failed') and (g.get('expires',0)>now or renewable(g,now))
    return {'configured':bool(client_id()),'status':'connected' if connected else 'expired' if g.get('token') else 'disconnected',
        'login':g.get('login',''),'revision':g.get('revision',''),
        'renewal':'reconnect' if g.get('refresh_failed') else 'renewing' if g.get('refresh_attempt') else 'automatic' if renewable(g,now) else 'legacy',
        'installation_url':installation,
        'selected':g.get('selected',''),'permissions':['Review the app permissions on GitHub before authorizing'],
        'pending':{'code':pending['user_code'],'expires':pending['expires'],'interval':pending.get('interval',5)} if pending.get('expires',0)>now else None}


def call(method,path,*,token=None,data=None):
    from guduu_personal.catalog import launch_policy
    if not launch_policy.allowed("connectors", "github"):raise Unavailable(launch_policy.ERROR)
    # Every path is built by this module, never supplied by the model or a remote response.
    base='https://api.github.com' if token else 'https://github.com'
    headers={'Accept':'application/vnd.github+json' if token else 'application/json','User-Agent':'GuDuu-personal-connection','X-GitHub-Api-Version':'2022-11-28'}
    if token:headers['Authorization']='Bearer '+token
    try:
        with httpx.Client(timeout=12,trust_env=False,follow_redirects=False) as c:
            with c.stream(method,base+path,headers=headers,data=data) as response:
                if response.status_code!=200:raise Unavailable('GitHub 暫時無法讀取，或目前帳號沒有權限。請檢查連接及倉庫授權。')
                chunks=[];size=0
                for chunk in response.iter_bytes():
                    if read_diagnostics.current():
                        read_diagnostics.current().check()
                    size+=len(chunk)
                    if size>2000000:raise ResponseTooLarge('GitHub 回覆過大，本次沒有讀取。')
                    chunks.append(chunk)
                import json
                result=json.loads(b''.join(chunks))
                if not isinstance(result,(dict,list)):raise ValueError()
                return result
    except ResponseTooLarge:
        if read_diagnostics.current():
            read_diagnostics.current().error = 'oversize'
        raise
    except Unavailable:raise
    except Exception as exc:
        trace = read_diagnostics.current()
        if trace and not trace.error:
            if isinstance(exc, httpx.ReadTimeout):
                trace.error = 'read_timeout'
            elif isinstance(exc, httpx.HTTPError):
                trace.error = 'network'
            else:
                read_diagnostics.failure(exc)
        raise Unavailable('GitHub 連接暫時無法使用，請稍後重新操作。') from None


def handle(api,actor,body):
    action=body.get('action')
    if action in ('github_repositories','github_select','github_browse','github_search'):
        return browse_action(api,actor,body)
    if action not in ('github_start','github_check','github_disconnect') or set(body)!={'action','revision'}:raise api.Rejected('INVALID_REQUEST')
    # Serialized with disconnect/send: pending authorization cannot resurrect a revoked connection.
    with api.database() as c:
        a=api.account(c,actor)
        if body['revision']!=a['revision']:raise api.Rejected('CHANGED',409)
        g=a.setdefault('github_connection',{});notice=''
        if action=='github_disconnect':
            a['github_connection']={'revision':uuid.uuid4().hex}
            c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
            notice='已中斷 GuDuu 的連接並移除保存的憑據。如需撤銷 GitHub 端授權，請前往 GitHub 應用程式設定。'
        elif not client_id():notice='平台尚未設定 GitHub 授權應用，目前無法連接。'
        elif action=='github_start':
            if g.get('pending',{}).get('expires',0)>time.time():notice='請先完成或等待目前的授權到期。'
            else:
                try:
                    v=call('POST','/login/device/code',data={'client_id':client_id(),'scope':'offline_access'})
                    if v.get('verification_uri')!='https://github.com/login/device' or not re.fullmatch(r'[A-Z0-9-]{6,16}',v.get('user_code','')) or not isinstance(v.get('device_code'),str):raise ValueError()
                    lifetime=int(v['expires_in']);interval=int(v['interval'])
                    if not 1<=lifetime<=1800 or not 1<=interval<=60:raise ValueError()
                    g['pending']={'device_code':v['device_code'],'user_code':v['user_code'],'expires':time.time()+lifetime,'interval':interval,'next':time.time()+interval,'client':client_id()}
                except (Unavailable,ValueError,KeyError,TypeError):notice='GitHub 授權暫時無法開始，請稍後再試。'
        else:
            pending=g.get('pending',{});now=time.time()
            if pending.get('client')!=client_id() or pending.get('expires',0)<=now:
                g.pop('pending',None);notice='授權已到期，請重新連接。'
            elif now<pending.get('next',0):notice='請稍候再檢查授權結果。'
            else:
                pending['next']=now+pending['interval']
                try:
                    v=call('POST','/login/oauth/access_token',data={'client_id':client_id(),'device_code':pending['device_code'],'grant_type':'urn:ietf:params:oauth:grant-type:device_code'})
                    error=v.get('error')
                    if error=='authorization_pending':notice='尚未完成 GitHub 授權。'
                    elif error=='slow_down':pending['interval']+=5;pending['next']=now+pending['interval'];notice='請稍候再檢查。'
                    elif error:g.pop('pending',None);notice='授權未完成，請重新連接。'
                    else:
                        credentials=token_pair(v,now);token=credentials['token']
                        user=call('GET','/user',token=token)
                        if not re.fullmatch('[A-Za-z0-9-]{1,39}',user.get('login','')):raise ValueError()
                        a['github_connection']={**credentials,'login':user['login'],'user_id':user.get('id'),'client':client_id(),'revision':uuid.uuid4().hex}
                        # Preserve the default only for the same verified GitHub identity.
                        if (g.get('user_id') is not None and g['user_id']==user.get('id')) or (g.get('user_id') is None and g.get('login','').lower()==user['login'].lower()):
                            a['github_connection']['selected']=g.get('selected','')
                        c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
                        notice='GitHub 已連接。只會讀取你在聊天中指定且有權限的倉庫。'
                except (Unavailable,ValueError,KeyError,TypeError):notice='無法確認授權，請重新連接。';g.pop('pending',None)
        a['revision']=uuid.uuid4().hex;api.save(c,actor,a)
        result=api.snapshot(c,actor);result['github_notice']=notice
    if api.identify()!=actor:raise api.Rejected('LOGIN_REQUIRED',401)
    return result


def token(a):
    g=a.get('github_connection',{})
    if g.get('client',client_id())!=client_id():raise Unavailable('GitHub 授權應用已變更，請重新連接。')
    if g.get('refresh_failed'):raise Unavailable('GitHub 自動續期未完成，請重新連接。')
    if g.get('refresh_attempt'):raise Unavailable('GitHub 正在續期，請稍後再試。')
    if not g.get('token'):raise Unavailable('請先到設定 → 能力與連接 → GitHub 連接本人的帳號。')
    if g.get('expires',0)<=time.time():raise Unavailable('GitHub 授權已到期，請重新連接。')
    return g['token']


def validate_page(payload, key, page):
    if not isinstance(payload, dict) or type(payload.get('total_count')) is not int:
        raise ValueError('incomplete')
    total, rows = payload['total_count'], payload.get(key)
    if (total < 0 or not isinstance(rows, list) or len(rows) != min(100, total-100*(page-1))
            or not all(isinstance(item, dict) for item in rows)):
        raise ValueError('incomplete')
    if key == 'installations' and any(not item.get('app_slug') for item in rows):
        raise ValueError('incomplete')


def repositories(a, *, max_pages=None):
    trace = read_diagnostics.current()
    read_diagnostics.stage('credential')
    try:
        access = token(a)
    except Unavailable:
        if trace:
            trace.error = 'connection'
        raise
    result=[];partial=False
    read_diagnostics.stage('installations')
    pages=0
    installs=call('GET','/user/installations?per_page=100',token=access)
    if trace:
        validate_page(installs, 'installations', 1)
    partial=installs.get('total_count',0)>100
    # Only this application's user-token-visible installations and repositories.
    slug=app_slug()
    if trace and not slug:
        trace.error = 'connection'
        raise Unavailable()
    for install in installs.get('installations',[])[:20]:
        if not slug or install.get('app_slug')!=slug or install.get('suspended_at'):continue
        iid=install.get('id')
        if trace and type(iid) is not int:raise ValueError('incomplete')
        if type(iid)!=int:continue
        for page in range(1,11):
            if max_pages is not None and pages>=max_pages:
                return sorted({r['name']:r for r in result}.values(),key=lambda r:r['name'].lower()),True
            pages+=1
            read_diagnostics.stage('repositories')
            response=call('GET',f'/user/installations/{iid}/repositories?per_page=100&page={page}',token=access)
            if trace:
                validate_page(response, 'repositories', page)
            rows=response.get('repositories',[])
            for repo in rows:
                name=repo.get('full_name','')
                if re.fullmatch(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}',name):
                    result.append({'name':name,'private':bool(repo.get('private'))})
                elif trace:
                    raise ValueError('incomplete')
            if page*100>=response.get('total_count',0):break
        else:partial=True
    if len(installs.get('installations',[]))>20:partial=True
    return sorted({r['name']:r for r in result}.values(),key=lambda r:r['name'].lower()),partial


def conversation_context(a, *, inspect=False):
    """Owner-private live facts only; never pass credentials or device codes to a model."""
    state=projection(a)
    result={k:state[k] for k in ('configured','status','login','selected')}
    result['inventory_status']='not_checked'
    if not inspect or state['status']!='connected':return result
    try:
        rows,partial=repositories(a,max_pages=2)
        result.update(inventory_status='checked',repositories=rows[:100],partial=partial or len(rows)>100)
    except Unavailable:
        # A remote outage or revoked access is not evidence of an empty inventory.
        result['inventory_status']='unavailable'
    return result


def conversation_binding(a):
    g=a.get('github_connection',{})
    return {'revision':g.get('revision',''),'status':projection(a)['status']}


def authorize(a,repo):
    if not isinstance(repo,str) or not re.fullmatch(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}',repo):raise Unavailable('請選擇有效倉庫。')
    rows,_=repositories(a)
    if not any(r['name'].lower()==repo.lower() for r in rows):raise Unavailable('此倉庫不在目前帳號授權清單中，請在 GitHub 檢查應用安裝與倉庫授權。')
    access=token(a);path='/repos/'+repo
    meta=call('GET',path,token=access)
    if meta.get('full_name','').lower()!=repo.lower():raise Unavailable('倉庫位置已變更，請重新選擇。')
    commit=call('GET',path+'/commits/'+quote(meta.get('default_branch','HEAD'),safe=''),token=access)
    sha=commit.get('sha','')
    if not re.fullmatch('[a-f0-9]{40}',sha):raise Unavailable('此倉庫尚無可讀取的提交。')
    return access,path,sha


def safe_path(value):
    if not isinstance(value,str) or len(value)>1000 or value.startswith('/') or any(v in ('.','..') for v in value.split('/')) or any(ord(c)<32 for c in value) or '\\' in value:raise Unavailable('檔案路徑無效。')
    return value


def contents(access,base,sha,path):
    path=safe_path(path)
    data=call('GET',base+'/contents/'+quote(path,safe='/')+'?ref='+sha,token=access)
    if isinstance(data,list):
        return {'kind':'directory','path':path,'entries':[{'path':r['path'],'name':r['name'],'kind':r['type']} for r in data if r.get('type') in ('dir','file')][:1000],'partial':len(data)>=1000}
    if data.get('type')!='file' or data.get('submodule_git_url') or data.get('target'):raise Unavailable('不讀取符號連結或子模組，請選擇一般文字檔案。')
    if data.get('encoding')!='base64' or data.get('size',100001)>100000:raise Unavailable('此檔案過大或不是可讀文字，請在 GitHub 查看。')
    try:
        text=base64.b64decode(data['content']).decode('utf-8')
        if '\x00' in text:raise ValueError()
    except Exception:raise Unavailable('此檔案不是可讀文字。') from None
    return {'kind':'file','path':path,'content':text[:40000],'partial':len(text)>40000}


def search(access,base,repo,query):
    # Quoted literal term plus a server-owned repo qualifier; user cannot expand scope.
    query=re.sub(r'[^\w ./$-]',' ',query,flags=re.U).strip()[:120]
    if not query:raise Unavailable('請輸入要搜尋的程式碼關鍵字。')
    v=call('GET','/search/code?'+urlencode({'q':'"'+query+'" repo:'+repo,'per_page':30}),token=access)
    return {'kind':'search','path':'','query':query,'entries':[{'name':x['path'],'path':x['path'],'kind':'file'} for x in v.get('items',[]) if x.get('repository',{}).get('full_name','').lower()==repo.lower()], 'partial':bool(v.get('incomplete_results')) or v.get('total_count',0)>30}


def browse_action(api,actor,body):
    action=body['action'];extra={'github_repositories':set(),'github_select':{'repository'},'github_browse':{'path'},'github_search':{'query'}}[action]
    if set(body)!={'action','revision'}|extra:raise api.Rejected('INVALID_REQUEST')
    with api.database() as c:
        a=api.account(c,actor)
        if body['revision']!=a['revision']:raise api.Rejected('CHANGED',409)
        revision=a.get('github_connection',{}).get('revision','')
    view=None;rows=None;partial=False;notice='';selected=None
    try:
        if action=='github_repositories':rows,partial=repositories(a)
        else:
            repo=body.get('repository') if action=='github_select' else a.get('github_connection',{}).get('selected','')
            access,base,sha=authorize(a,repo)
            if action=='github_select':selected=repo;view=contents(access,base,sha,'')
            elif action=='github_browse':view=contents(access,base,sha,body['path'])
            else:
                if not isinstance(body['query'],str):raise Unavailable('搜尋內容無效。')
                view=search(access,base,repo,body['query'])
            view.update(repository=repo,commit=sha)
    except Unavailable as exc:notice=str(exc)
    with api.database() as c:
        latest=api.account(c,actor)
        if latest['revision']!=body['revision'] or latest.get('github_connection',{}).get('revision','')!=revision:raise api.Rejected('CHANGED',409)
        if selected:
            latest['github_connection'].update(selected=selected,revision=uuid.uuid4().hex)
            latest['revision']=uuid.uuid4().hex
            c.execute("UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'",(actor,))
            api.save(c,actor,latest)
        result=api.snapshot(c,actor)
        result.update(github_notice=notice,github_view=view)
        if rows is not None:result.update(github_repositories=rows,github_partial=partial)
    if api.identify()!=actor:raise api.Rejected('LOGIN_REQUIRED',401)
    return result


def target(text,a=None):
    matches=re.findall(r'https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,100})(?=[\s/?#。，、）)]|$)',text)
    intent=re.search(r'讀取|\u8bfb取|查看|閱讀|\u9605\u8bfb|介紹|介\u7ecd|\u603b\u7ed3|總結|分析|read|summari[sz]e|inspect|search|搜尋|搜索|查找|解釋|解\u91ca|定位|檢查|\u68c0查|修復|修\u590d|為什麼|\u4e3a什\u4e48|\u8865丁|補丁|修改方案|\bpatch\b|\bfix\b',text,re.I)
    if len(matches)==1 and intent:return matches[0]
    selected=(a or {}).get('github_connection',{}).get('selected','')
    if selected and intent and re.search(r'倉庫|\u4ed3\u5e93|代碼|代\u7801|程式|專案|[\u9879項]目|repo|code|file|檔案|文件|函數|函\u6570|bug|README|目錄|目\u5f55|\bPR\b|\bCI\b',text,re.I):return tuple(selected.split('/'))
    return None

def bounded_context(value, limit=8000):
    """Keep external context inside the existing model gateway message limit."""
    result=copy.deepcopy(value)
    def strings(node):
        found=[]
        if isinstance(node,dict):
            for key,item in node.items():
                if key in ('content','summary','message','body','title') and isinstance(item,str) and len(item)>160:
                    found.append((len(item),node,key))
                else:found.extend(strings(item))
        elif isinstance(node,list):
            for item in node:found.extend(strings(item))
        return found
    while len(json.dumps(result,ensure_ascii=False))>limit:
        result['truncated']=True
        if len(result.get('paths',[]))>1:
            result['paths']=result['paths'][:len(result['paths'])//2];result['partial']=True;continue
        candidates=strings(result)
        if candidates:
            _,parent,key=max(candidates,key=lambda item:item[0])
            parent[key]=parent[key][:len(parent[key])//2]+'…';parent['partial']=True;continue
        diagnostics=result.get('diagnostics',{})
        lists=[diagnostics.get('checks',[]),diagnostics.get('jobs',[]),result.get('files',[])]
        longest=max(lists,key=len)
        if len(longest)>1:del longest[len(longest)//2:];continue
        raise Unavailable('資料超過本次分析上限，請指定更小的檔案或問題範圍。')
    return result


def read(a,repo,text='',choose=None):
    name='/'.join(repo);access,base,sha=authorize(a,name)
    pr=re.search(r'https://github\.com/'+re.escape(name)+r'/pull/([1-9][0-9]{0,8})(?:[/?#\s]|$)',text,re.I)
    run=re.search(r'https://github\.com/'+re.escape(name)+r'/actions/runs/([1-9][0-9]{0,16})(?:[/?#\s]|$)',text,re.I)
    if pr or run:return diagnostics(a,name,access,base,pr.group(1) if pr else None,run.group(1) if run else None)
    commit=call('GET',base+'/git/commits/'+sha,token=access)
    tree_sha=commit.get('tree',{}).get('sha','')
    if not re.fullmatch('[a-f0-9]{40}',tree_sha):raise Unavailable('無法取得倉庫目錄版本。')
    # Explicit text-file paths do not need the complete repository tree.
    explicit_paths=[]
    for value in re.findall(r'(?<![A-Za-z0-9_./-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.[A-Za-z0-9_-]{1,15})(?![A-Za-z0-9_./-])',re.sub(r'https?://[^\s]+','',text)):
        try:safe_path(value)
        except Unavailable:continue
        if value not in explicit_paths:explicit_paths.append(value)
    if explicit_paths:
        tree={'tree':[{'path':p,'type':'blob','mode':'100644','size':0} for p in explicit_paths[:4]],'truncated':False}
    else:
        try:
            tree=call('GET',base+'/git/trees/'+tree_sha+'?recursive=1',token=access)
        except ResponseTooLarge:
            # Large repositories must not prevent a bounded read of a small file.
            # Enumerate only a bounded breadth-first inventory at the frozen commit.
            queue=[('',tree_sha)];entries=[];requests=0
            while queue and requests<12 and len(entries)<1500:
                prefix,current=queue.pop(0);requests+=1
                try:part=call('GET',base+'/git/trees/'+current,token=access)
                except ResponseTooLarge:continue
                for item in part.get('tree',[]):
                    path=prefix+item.get('path','')
                    if item.get('type')=='tree' and re.fullmatch('[a-f0-9]{40}',item.get('sha','')):
                        if len(queue)<200:queue.append((path+'/',item['sha']))
                    elif item.get('type')=='blob':entries.append(dict(item,path=path))
                    if len(entries)>=1500:break
            tree={'tree':entries,'truncated':True}
    paths=[x['path'] for x in tree.get('tree',[]) if x.get('type')=='blob' and x.get('mode')=='100644' and x.get('size',100001)<=100000 and not re.search(r'(^|/)(\.env[^/]*|id_rsa|id_ed25519|[^/]*\.(pem|key|p12|pfx))$',x.get('path',''),re.I)]
    # The model may only choose from this bounded, current repository inventory.
    inventory=paths[:1500];limited=bool(tree.get('truncated')) or len(paths)>len(inventory)
    explicit=[p for p in inventory if p in text]
    chosen=explicit[:4]
    if not chosen and choose:
        proposed=choose(bounded_context({'repository':name,'commit':sha,'paths':inventory,'partial':limited}))
        if isinstance(proposed,list):chosen=[p for p in proposed if isinstance(p,str) and p in inventory][:4]
    if not chosen:
        chosen=[p for p in inventory if p.lower() in ('readme.md','readme.rst','readme','package.json','pyproject.toml')][:4]
    files=[];unread=[];budget=30000
    for path in dict.fromkeys(chosen):
        try:
            v=contents(access,base,sha,path)
            if v['kind']!='file':continue
            value=v['content'][:min(12000,budget)];budget-=len(value)
            files.append({'path':path,'content':value,'partial':v['partial'] or len(value)<len(v['content']),'url':'https://github.com/'+name+'/blob/'+sha+'/'+quote(path,safe='/')})
        except Unavailable:unread.append(path)
        if budget<=0:break
    # Recheck current installation authorization before handing excerpts to the model.
    authorize(a,name)
    if not files:raise Unavailable('尚未找到可讀的相關程式碼，請在設定查看目錄後，於聊天指定檔案路徑。')
    return bounded_context({'repository':name,'commit':sha,'files':files,'unread':unread,'truncated':limited or any(f['partial'] for f in files),'scope':'最多四個相關文字檔案，並非完整倉庫審查。'})


def diagnostics(a,name,access,base,pr_number=None,run_id=None):
    files=[];details={};partial=False;budget=18000
    try:
        if pr_number:
            pr=call('GET',base+'/pulls/'+pr_number,token=access)
            head=pr['head']['sha']
            details={'kind':'pull_request','number':int(pr_number),'title':str(pr.get('title',''))[:500],'body':str(pr.get('body') or '')[:600],'state':pr.get('state'),'head':head,'base':pr.get('base',{}).get('sha')}
            changes=call('GET',base+'/pulls/'+pr_number+'/files?per_page=100',token=access)
            partial=pr.get('changed_files',0)>len(changes)
            for f in changes:
                patch=str(f.get('patch') or '')
                value=patch[:min(9000,budget)];budget-=len(value)
                files.append({'path':f['filename'],'content':value,'partial':not patch or len(value)<len(patch),'status':f.get('status'),'url':'https://github.com/'+name+'/pull/'+pr_number+'/files'})
                if budget<=0 or len(files)>=12:partial=True;break
        else:
            run=call('GET',base+'/actions/runs/'+run_id,token=access)
            if run.get('repository',{}).get('full_name','').lower()!=name.lower():raise Unavailable('此 CI 執行不屬於所選倉庫。')
            head=run['head_sha']
            details={'kind':'workflow_run','id':run_id,'name':run.get('name'),'status':run.get('status'),'conclusion':run.get('conclusion'),'head':head}
            jobs=call('GET',base+'/actions/runs/'+run_id+'/jobs?per_page=100',token=access)
            details['jobs']=[{'name':str(j.get('name') or '')[:200],'status':j.get('status'),'conclusion':j.get('conclusion'),'steps':[{'name':str(step.get('name') or '')[:200],'conclusion':step.get('conclusion'),'number':step.get('number')} for step in j.get('steps',[])][:15]} for j in jobs.get('jobs',[])][:10]
            partial=jobs.get('total_count',0)>10 or any(len(j.get('steps',[]))>15 for j in jobs.get('jobs',[]))
        if not re.fullmatch('[a-f0-9]{40}',head):raise Unavailable('無法確認 PR 或 CI 對應的程式碼版本。')
        if run_id:
            # A commit can have many later reruns. Read checks belonging to this
            # exact run's jobs rather than unrelated/latest checks on the commit.
            check_rows=[]
            for job in jobs.get('jobs',[])[:10]:
                match=re.fullmatch(r'https://api\.github\.com'+re.escape(base)+r'/check-runs/([1-9][0-9]*)',str(job.get('check_run_url','')))
                if match:check_rows.append(call('GET',base+'/check-runs/'+match.group(1),token=access))
            checks={'check_runs':check_rows,'total_count':len(check_rows)}
        else:checks=call('GET',base+'/commits/'+head+'/check-runs?per_page=100',token=access)
        details['checks']=[]
        annotation_reads=0
        for check in checks.get('check_runs',[])[:12]:
            item={'name':check.get('name'),'status':check.get('status'),'conclusion':check.get('conclusion'),'summary':str(check.get('output',{}).get('summary') or '')[:700]}
            if check.get('conclusion') not in ('success','skipped','neutral') and type(check.get('id'))==int and annotation_reads<3:
                annotations=call('GET',base+'/check-runs/'+str(check['id'])+'/annotations?per_page=30',token=access)
                annotation_reads+=1
                item['annotations']=[{k:x.get(k) for k in ('path','start_line','end_line','annotation_level','message','title')} for x in annotations][:8]
                for x in item['annotations']:
                    x['message']=str(x.get('message') or '')[:600]
            details['checks'].append(item)
        partial=partial or checks.get('total_count',0)>12
        authorize(a,name)
        if pr_number and call('GET',base+'/pulls/'+pr_number,token=access).get('head',{}).get('sha')!=head:raise Unavailable('PR 在讀取期間已更新，請重新提問。')
    except Unavailable as exc:
        raise Unavailable('無法完整讀取 PR／CI，可能尚未授權 Pull requests、Checks 或 Actions 的唯讀權限。請檢查 GitHub 應用權限後重試。'+str(exc)) from None
    if len(json.dumps(details,ensure_ascii=False))>45000:raise Unavailable('PR／CI 資訊過大，請縮小問題範圍。')
    url='https://github.com/'+name+('/pull/'+pr_number if pr_number else '/actions/runs/'+run_id)
    return bounded_context({'repository':name,'commit':head,'files':files,'diagnostics':details,'url':url,'truncated':partial or any(f['partial'] for f in files),'scope':'僅分析此次取得的差異、檢查摘要與錯誤註記；不包含完整執行日誌，不提交或執行程式碼。'})
