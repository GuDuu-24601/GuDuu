# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit, actor-bound draft delivery. No model tools, retries or ref updates."""
import fcntl
import hashlib
import os
import re
import time
import uuid
from urllib.parse import quote, urlencode
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.connectors import github_connection as github

SHA = re.compile(r'^[a-f0-9]{40}$')


def projection(doc):
    proposal = doc.get('code_proposal') or {}
    operation = doc.get('draft_pr')
    if proposal.get('version') != 2 or not proposal.get('files'):
        return None
    result = {'available': True, 'enabled': os.environ.get('PERSONAL_GITHUB_DRAFT_PR') == '1',
              'repository': proposal['repository'], 'commit': proposal['commit'],
              'files': [v['path'] for v in proposal['files']], 'state': 'unprepared'}
    if operation:
        result.update({k: operation[k] for k in ('id', 'state', 'base', 'branch', 'notice', 'url', 'expires') if k in operation})
    return result


def sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise github.Unavailable('無法核對程式碼版本，請重新產生方案。')
    return value


def branch(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_./-]{1,180}', value) or any(x in value for x in ('..','//','@{')) or value.endswith(('/', '.', '.lock')) or value.startswith(('/', '.')):
        raise github.Unavailable('此分支名稱尚不支援交付，請改用一般分支。')
    return value


def baseline(a, proposal):
    access, base, _ = github.authorize(a, proposal['repository'])
    meta = github.call('GET', base, token=access)
    if type(meta.get('id')) != int:
        raise github.Unavailable('無法確認倉庫身份。')
    target = meta['default_branch']
    source = proposal.get('source_url', '')
    pr = re.fullmatch(r'https://github.com/'+re.escape(proposal['repository'])+r'/pull/([0-9]+)', source)
    run = re.fullmatch(r'https://github.com/'+re.escape(proposal['repository'])+r'/actions/runs/([0-9]+)', source)
    if pr:
        info = github.call('GET', base+'/pulls/'+pr[1], token=access)
        if info.get('state') != 'open' or info.get('head',{}).get('repo',{}).get('id') != meta['id']:
            raise github.Unavailable('只支援同倉庫仍開啟的 PR；請針對目前分支重新產生方案。')
        target = info['head']['ref']
    elif run:
        info = github.call('GET', base+'/actions/runs/'+run[1], token=access)
        target = info.get('head_branch')
    target = branch(target)
    ref = github.call('GET', base+'/git/ref/heads/'+quote(target,safe=''), token=access)
    if ref.get('object',{}).get('sha') != proposal['commit']:
        raise github.Unavailable('基礎分支已變更，請重新產生並審閱補丁。')
    commit = github.call('GET', base+'/git/commits/'+sha(proposal['commit']), token=access)
    tree = sha(commit['tree']['sha'])
    entries = []
    for item in proposal['files']:
        path = item['path']; github.safe_path(path)
        if path.lower().startswith('.github/workflows/') or path.lower().split('/')[-1].startswith('.env'):
            raise github.Unavailable('本輪不寫入工作流程或憑據檔案。')
        original = github.contents(access, base, proposal['commit'], path)
        if original['kind'] != 'file' or original['partial'] or hashlib.sha256(original['content'].encode()).hexdigest() != item['before_sha256']:
            raise github.Unavailable('檔案與預覽版本不符，請重新產生補丁。')
        if hashlib.sha256(item['content'].encode()).hexdigest() != item['after_sha256']:
            raise github.Unavailable('補丁資料無法核對，請重新產生。')
        # Resolve each directory separately; recursive trees may be truncated.
        tree_id = tree
        for index, part in enumerate(path.split('/')):
            listing = github.call('GET', base+'/git/trees/'+tree_id, token=access)
            if listing.get('truncated'): raise github.Unavailable('檔案目錄不完整，尚未寫入。')
            entry = next((v for v in listing['tree'] if v['path']==part), None)
            if not entry: raise github.Unavailable('檔案不存在，請重新產生補丁。')
            if index < len(path.split('/'))-1:
                if entry['type'] != 'tree': raise github.Unavailable('不支援連結路徑。')
                tree_id = sha(entry['sha'])
            elif entry['type'] != 'blob' or entry['mode'] not in ('100644','100755'):
                raise github.Unavailable('僅支援一般文字檔案。')
        entries.append({'path':path, 'mode':entry['mode'], 'type':'blob', 'content':item['content']})
    return access, base, {'repository_id':meta['id'], 'base':target, 'tree':tree, 'entries':entries}


def write_permissions(a, repository):
    access=github.token(a)
    installs=github.call('GET','/user/installations?per_page=100',token=access)
    slug=github.app_slug()
    for install in installs.get('installations',[])[:20]:
        if not slug or install.get('app_slug')!=slug or install.get('suspended_at'):
            continue
        permissions=install.get('permissions',{})
        if permissions.get('contents')!='write' or permissions.get('pull_requests')!='write':continue
        iid=install.get('id')
        if type(iid)!=int:continue
        for page in range(1,11):
            result=github.call('GET',f'/user/installations/{iid}/repositories?per_page=100&page={page}',token=access)
            if any(r.get('full_name','').lower()==repository.lower() for r in result.get('repositories',[])):
                meta=github.call('GET','/repos/'+repository,token=access)
                if meta.get('permissions',{}).get('push') is True:return
            if page*100>=result.get('total_count',0):break
    raise github.Unavailable('目前倉庫尚未授予 Contents／Pull requests 寫入權限，或本人沒有推送權限。請先在 GitHub 接受權限更新；目前未寫入。')


def write(access, base, endpoint, payload):
    # Only immutable objects, new references and pull requests can be created.
    if endpoint not in ('/git/blobs','/git/trees','/git/commits','/git/refs','/pulls'):
        raise ValueError('unsupported write')
    try:
        with httpx.Client(timeout=20, trust_env=False, follow_redirects=False) as client:
            with client.stream('POST','https://api.github.com'+base+endpoint,
                               headers={'Authorization':'Bearer '+access,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'}, json=payload) as response:
                if response.status_code != 201: raise ValueError('write result not confirmed')
                raw=b''
                for chunk in response.iter_bytes():
                    raw+=chunk
                    if len(raw)>200000: raise ValueError('response too large')
                import json
                value=json.loads(raw)
                if not isinstance(value,dict):raise ValueError('invalid response')
                return value
    except Exception:
        raise github.Unavailable('寫入結果尚未確認。請核對結果，不要重新提交；已完成的步驟會保留。') from None


def handle(api, actor, body):
    action=body.get('action')
    allowed={'proposal_prepare','proposal_confirm','proposal_check','proposal_cancel'}
    required={'action','revision','turn'} | ({'confirmation'} if action!='proposal_prepare' else set())
    if action not in allowed or set(body)!=required or type(body.get('turn'))!=str:
        raise api.Rejected('INVALID_REQUEST')
    lock_path=api.ROOT/('draft-pr-'+actor+'.lock')
    with open(lock_path,'a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise api.Rejected('CHANGED',409) from None
        def read():
            with api.database() as c:
                a=api.account(c,actor)
                row=c.execute('SELECT * FROM turns WHERE actor=? AND thread=? AND id=?',(actor,a['thread'],body['turn'])).fetchone()
                if not row or row['status']!='succeeded':raise api.Rejected('NOT_FOUND',404)
                return a,api.unseal(actor,row['id'],row['document'])
        def persist(doc):
            with api.database() as c:
                c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(api.seal(actor,body['turn'],doc),actor,body['turn']))
        a,doc=read(); proposal=doc.get('code_proposal') or {}; operation=doc.get('draft_pr')
        if a['revision']!=body['revision']:raise api.Rejected('CHANGED',409)
        if proposal.get('version')!=2 or not 1<=len(proposal.get('files',[]))<=3:raise api.Rejected('INVALID_REQUEST')
        if action!='proposal_prepare' and (not operation or operation['id']!=body['confirmation']):raise api.Rejected('CHANGED',409)
        try:
            if action=='proposal_prepare':
                if operation and operation['state'] not in ('cancelled','stale','failed'):
                    raise github.Unavailable('此方案已有交付記錄，請使用原記錄確認或核對。')
                _,_,target=baseline(a,proposal)
                operation={'id':uuid.uuid4().hex,'state':'prepared','base':target['base'],
                           'branch':'guduu/preview-'+uuid.uuid4().hex,'repository_id':target['repository_id'],
                           'connection':a.get('github_connection',{}).get('revision'), 'expires':time.time()+600,
                           'notice':'請審閱後確認。僅建立新分支和草稿 PR；可能觸發倉庫自身的工作流程。'}
                doc['draft_pr']=operation;persist(doc)
            elif action=='proposal_cancel':
                if operation['state']!='prepared':raise github.Unavailable('已開始交付不能撤回；請核對已完成的步驟。')
                operation.update(state='cancelled',notice='已取消，沒有提交交付。');persist(doc)
            elif action=='proposal_check':
                # Read only. Never resume or resend an uncertain write.
                access,base,_=github.authorize(a,proposal['repository'])
                meta=github.call('GET',base,token=access)
                if meta.get('id')!=operation['repository_id']:raise github.Unavailable('倉庫身份已變更，不能核對。')
                if operation.get('commit'):
                    refs=github.call('GET',base+'/git/matching-refs/heads/'+quote(operation['branch'],safe=''),token=access)
                    match=next((v for v in refs if v['ref']=='refs/heads/'+operation['branch'] and v['object']['sha']==operation['commit']),None)
                    pulls=github.call('GET',base+'/pulls?'+urlencode({'state':'all','head':proposal['repository'].split('/')[0]+':'+operation['branch'],'base':operation['base']}),token=access)
                    pr=next((v for v in pulls if v.get('head',{}).get('sha')==operation['commit'] and v.get('draft') is True and v.get('body','').endswith(operation['id'])),None)
                    if pr and match:operation.update(state='completed',url=pr_url(proposal['repository'],pr),notice='已核對原草稿 PR；沒有重送。')
                    else:operation['notice']='尚未找到完整交付回執。原記錄保留，不會重送；請在 GitHub 核對。'
                else:operation['notice']='沒有可核對的完整提交回執，不會重送；請保留此記錄。'
                persist(doc)
            else:
                if operation['state']!='prepared':raise github.Unavailable('此確認已使用，請核對原交付結果。')
                if operation['expires']<time.time():
                    operation.update(state='stale',notice='確認已過期，請重新準備。');persist(doc)
                    raise github.Unavailable(operation['notice'])
                if os.environ.get('PERSONAL_GITHUB_DRAFT_PR')!='1':
                    raise github.Unavailable('平台尚未啟用草稿 PR 寫入。GitHub Contents 與 Pull requests 需另行授權讀寫；目前未寫入。')
                def authorize():
                    if api.identify()!=actor:raise api.Rejected('LOGIN_REQUIRED',401)
                    latest,_=read()
                    if latest.get('github_connection',{}).get('revision')!=operation['connection']:
                        raise github.Unavailable('GitHub 連接已變更，請重新產生方案。')
                    write_permissions(latest,proposal['repository'])
                    access,base,target=baseline(latest,proposal)
                    if target['base']!=operation['base'] or target['repository_id']!=operation['repository_id']:
                        raise github.Unavailable('交付目標已變更，請重新產生方案。')
                    return access,base,target
                access,base,target=authorize()
                existing=github.call('GET',base+'/git/matching-refs/heads/'+quote(operation['branch'],safe=''),token=access)
                if any(v['ref']=='refs/heads/'+operation['branch'] for v in existing):raise github.Unavailable('新分支名稱已存在，尚未寫入。')
                def step(name,endpoint,payload):
                    access,base,_=authorize()
                    operation.update(state='uncertain',notice='正在建立草稿 PR，結果待核對。',stage=name)
                    persist(doc)  # Commit intention before every external effect.
                    return write(access,base,endpoint,payload)
                try:
                    tree=sha(step('tree','/git/trees',{'base_tree':target['tree'],'tree':target['entries']})['sha'])
                    operation['tree']=tree;persist(doc)
                    commit=sha(step('commit','/git/commits',{'message':'GuDuu reviewed patch '+operation['id'],'tree':tree,'parents':[proposal['commit']]})['sha'])
                    operation['commit']=commit;persist(doc)
                except github.Unavailable:
                    # Trees and commits are unreferenced immutable objects. Until the
                    # branch ref exists nothing is visible in the repository, so this
                    # attempt is closed as failed and may be prepared again.
                    if operation.get('state')!='uncertain' or operation.get('stage') not in ('tree','commit'):raise
                    operation.update(state='failed')
                    raise github.Unavailable('尚未建立分支或草稿 PR；這次交付未完成，可重新準備後再確認。') from None
                ref=step('branch','/git/refs',{'ref':'refs/heads/'+operation['branch'],'sha':commit})
                if ref.get('object',{}).get('sha')!=commit:raise github.Unavailable('新分支結果待核對。')
                operation['branch_created']=True;persist(doc)
                pr=step('pull','/pulls',{'title':'GuDuu: reviewed code proposal','head':operation['branch'],'base':operation['base'],'draft':True,
                    'body':'User-confirmed patch preview. No tests or CI reruns were performed by GuDuu. Review before merging.\n\nGuDuu receipt: '+operation['id']})
                if pr.get('draft') is not True or pr.get('head',{}).get('sha')!=commit:raise github.Unavailable('草稿 PR 結果待核對。')
                operation.update(state='completed',url=pr_url(proposal['repository'],pr),notice='草稿 PR 已建立，等待你審閱；未合併。');persist(doc)
        except github.Unavailable as exc:
            if operation:
                operation['notice']=str(exc);persist(doc)
            notice=str(exc)
        else:notice=''
        if api.identify()!=actor:raise api.Rejected('LOGIN_REQUIRED',401)
        with api.database() as c:result=api.snapshot(c,actor)
        result['proposal_notice']=notice
        return result


def pr_url(repository,pr):
    if type(pr.get('number'))!=int or pr['number']<1:raise github.Unavailable('無法核對 PR 連結。')
    return 'https://github.com/'+repository+'/pull/'+str(pr['number'])
