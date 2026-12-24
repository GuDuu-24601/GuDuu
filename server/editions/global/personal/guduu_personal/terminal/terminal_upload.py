# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit terminal snapshots delivered to a new GitHub branch, never a ref update."""
import base64
import fcntl
import hashlib
import os
import re
import time
import uuid
from urllib.parse import quote
from guduu_personal.terminal import draft_pr
from guduu_personal.connectors import github_connection as github


def safe_file(path):
    github.safe_path(path)
    parts = path.lower().split('/')
    if not path or any(not p or p in ('.git', '.ssh', 'node_modules') or p.startswith('.env') for p in parts) or path.lower().startswith('.github/workflows/') or parts[-1] in ('id_rsa', 'id_ed25519', '.npmrc', '.netrc') or parts[-1].endswith(('.pem', '.p12', '.pfx', '.key')):
        raise github.Unavailable('不上傳憑據、工作流程、依賴目錄或 Git 內部文件。')
    return path


def validate(snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != {'commit', 'files'}:
        raise github.Unavailable('無法核對本地快照。')
    draft_pr.sha(snapshot['commit'])
    files = snapshot['files']
    if not isinstance(files, list) or not 1 <= len(files) <= 256:
        raise github.Unavailable('Each upload supports 1–256 files; split larger changes.')
    seen = set(); total = 0
    for item in files:
        if not isinstance(item, dict) or set(item) not in ({'path', 'before_sha256', 'content', 'mode'}, {'path', 'before_sha256', 'content', 'mode', 'encoding'}):
            raise github.Unavailable('本地文件快照無效。')
        path = safe_file(item['path'])
        if path in seen or item['mode'] not in ('100644', '100755'):
            raise github.Unavailable('不支持重複路徑、鏈接或子模塊。')
        seen.add(path)
        before = item['before_sha256']
        if before is not None and (not isinstance(before, str) or not re.fullmatch('[a-f0-9]{64}', before)):
            raise github.Unavailable('文件基線無效。')
        content = item['content']
        if content is None:
            if before is None: raise github.Unavailable('Deleted files require a base hash.')
            continue
        try:
            raw = base64.b64decode(content, validate=True) if item.get('encoding') == 'base64' else content.encode('utf-8')
        except (ValueError, TypeError, AttributeError): raise github.Unavailable('Invalid file encoding.') from None
        if item.get('encoding', 'utf-8') not in ('base64','utf-8') or len(raw)>1_000_000:
            raise github.Unavailable('Each file must be at most 1 MB.')
        total += len(raw)
    if total > 2_000_000: raise github.Unavailable('Snapshot exceeds 2 MB; split the changes.')
    return snapshot


def target(a):
    repository = a.get('github_connection', {}).get('selected', '')
    access, base, commit = github.authorize(a, repository)
    meta = github.call('GET', base, token=access)
    if type(meta.get('id')) != int:
        raise github.Unavailable('倉庫身份無效。')
    return access, base, {'repository': repository, 'repository_id': meta['id'], 'base': draft_pr.branch(meta['default_branch']), 'commit': commit}


def entries(access, base, snapshot):
    commit = github.call('GET', base + '/git/commits/' + snapshot['commit'], token=access)
    root = draft_pr.sha(commit['tree']['sha']); result = []
    for item in snapshot['files']:
        tree = root; entry = None
        parts = item['path'].split('/')
        for index, part in enumerate(parts):
            listing = github.call('GET', base + '/git/trees/' + tree, token=access)
            if listing.get('truncated'):
                raise github.Unavailable('遠程目錄不完整，未上傳。')
            entry = next((v for v in listing['tree'] if v['path'] == part), None)
            if entry is None:
                break
            if index < len(parts) - 1:
                if entry['type'] != 'tree':
                    raise github.Unavailable('遠程父路徑不是目錄。')
                tree = draft_pr.sha(entry['sha'])
        if entry is not None:
            if entry['type'] != 'blob' or entry['mode'] not in ('100644', '100755'):
                raise github.Unavailable('遠程文件不是普通文本文件。')
            original = github.call('GET', base + '/git/blobs/' + draft_pr.sha(entry['sha']), token=access)
            if original.get('encoding') != 'base64' or hashlib.sha256(base64.b64decode(original['content'].replace('\n',''), validate=True)).hexdigest() != item['before_sha256']:
                raise github.Unavailable('本地基線與遠程文件不一致，未上傳。')
        elif item['before_sha256'] is not None:
            raise github.Unavailable('遠程文件不存在，基線不一致。')
        result.append({'path': item['path'], 'mode': item['mode'], 'type': 'blob', **({'sha':None} if item['content'] is None else {'content': item['content'], 'encoding': item.get('encoding','utf-8')})})
    return root, result


def projection(op):
    if not op: return None
    return {k: op[k] for k in ('pr_url', 'id', 'state', 'repository', 'base', 'branch', 'commit', 'url', 'notice', 'files', 'expires') if k in op}


def handle(api, actor, body):
    action = body.get('action')
    task = body.get('task')
    if 'task' in body and (type(task) is not str or not re.fullmatch(r'[a-f0-9]{32}', task)):
        raise api.Rejected('INVALID_REQUEST')
    required = {'action', 'revision'} | ({'snapshot'} if action == 'terminal_upload_prepare' else {'id'} if action in ('terminal_upload_confirm','terminal_upload_pr') else set())
    if 'task' in body: required.add('task')
    if action not in ('terminal_upload_base', 'terminal_upload_prepare', 'terminal_upload_confirm', 'terminal_upload_check', 'terminal_upload_pr') or set(body) != required:
        raise api.Rejected('INVALID_REQUEST')
    def owned_task(c):
        if task is None:
            return  # Legacy clients retain their separate actor-only receipt.
        table = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_local_tasks'").fetchone()
        if not table or not c.execute('SELECT 1 FROM personal_local_tasks WHERE actor=? AND task=?', (actor, task)).fetchone():
            raise api.Rejected('TASK_NOT_FOUND', 404)
    with api.database() as c:
        owned_task(c)
    key = hashlib.sha256(actor.encode()).hexdigest()
    if task is not None: key += '-' + task
    path = api.ROOT / ('terminal-upload-' + key + '.json')
    with open(str(path) + '.lock', 'a') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise api.Rejected('CHANGED', 409) from None
        op = api.unseal(actor, 'terminal-upload', path.read_text()) if path.exists() else None
        def save():
            temporary = path.with_suffix('.tmp')
            with open(temporary, 'w', opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
                f.write(api.seal(actor, 'terminal-upload', op)); f.flush(); os.fsync(f.fileno())
            os.replace(temporary, path)
        def account():
            if api.identify() != actor: raise api.Rejected('LOGIN_REQUIRED', 401)
            with api.database() as c:
                owned_task(c)
                a = api.account(c, actor)
            if a['revision'] != body['revision']: raise api.Rejected('CHANGED', 409)
            return a
        def authorized():
            a = account()
            if a.get('github_connection', {}).get('revision') != op['connection']:
                raise github.Unavailable('GitHub 連接已變化，請重新準備上傳。')
            access, base, current = target(a)
            if any(current[k] != op[k] for k in ('repository', 'repository_id', 'base')) or current['commit'] != op['snapshot']['commit']:
                raise github.Unavailable('遠程基線已變化，請重新準備上傳；不會覆蓋新代碼。')
            draft_pr.write_permissions(a, op['repository'])
            return access, base
        try:
            a = account()
            if action == 'terminal_upload_base':
                _, _, current = target(a)
                return {'terminal_upload': {'target': current, 'operation': projection(op)}}
            if action == 'terminal_upload_prepare':
                if op and op['state'] == 'uncertain':
                    raise github.Unavailable('上一筆上傳結果尚未確認，請先核對；不會重複上傳。')
                snapshot = validate(body['snapshot'])
                access, base, current = target(a)
                if snapshot['commit'] != current['commit']:
                    raise github.Unavailable('遠程分支已經變化，請重新讀取並預覽。')
                draft_pr.write_permissions(a, current['repository'])
                tree, changes = entries(access, base, snapshot)
                op = {**current, 'id': uuid.uuid4().hex, 'state': 'prepared', 'branch': 'guduu/terminal-' + uuid.uuid4().hex,
                      'connection': a.get('github_connection', {}).get('revision'), 'expires': time.time() + 600,
                      'snapshot': snapshot, 'tree': tree, 'entries': changes, 'files': [v['path'] for v in changes],
                      'notice': '確認後上傳預覽中的文件快照到新分支，可能觸發倉庫工作流程；不合併主分支。'}
                account(); save()
            elif action == 'terminal_upload_confirm':
                if not op or op['id'] != body['id'] or op['state'] != 'prepared':
                    raise github.Unavailable('此上傳確認已失效或使用，請核對已有結果。')
                if op['expires'] < time.time():
                    op['state'] = 'expired'; save(); raise github.Unavailable('預覽已過期，請重新準備。')
                access, base = authorized()
                existing = github.call('GET', base + '/git/matching-refs/heads/' + quote(op['branch'], safe=''), token=access)
                if existing: raise github.Unavailable('目標分支已存在，未上傳。')
                def step(name, endpoint, payload):
                    access, base = authorized()
                    op.update(state='uncertain', stage=name, notice='正在上傳，結果待核對。'); save()
                    return draft_pr.write(access, base, endpoint, payload)
                changes=[]
                for item in op['entries']:
                    item=dict(item)
                    if 'content' in item:
                        blob=step('blob','/git/blobs',{'content':item.pop('content'),'encoding':item.pop('encoding','utf-8')})
                        item['sha']=draft_pr.sha(blob['sha'])
                    changes.append(item)
                tree = draft_pr.sha(step('tree', '/git/trees', {'base_tree': op['tree'], 'tree': changes})['sha'])
                op['uploaded_tree'] = tree; save()
                commit = draft_pr.sha(step('commit', '/git/commits', {'message': 'GuDuu terminal changes ' + op['id'], 'tree': tree, 'parents': [op['snapshot']['commit']]})['sha'])
                op['commit'] = commit; save()
                ref = step('branch', '/git/refs', {'ref': 'refs/heads/' + op['branch'], 'sha': commit})
                if ref.get('object', {}).get('sha') != commit: raise github.Unavailable('分支上傳回執不完整，請核對。')
                op.update(state='completed', url='https://github.com/' + op['repository'] + '/tree/' + op['branch'], notice='新分支已上傳，未合併主分支。'); save()
            elif action == 'terminal_upload_pr':
                if not op or op['id'] != body['id'] or op['state'] != 'completed': raise github.Unavailable('Upload and verify a branch first.')
                access, base, current = target(a)
                if any(current[k] != op[k] for k in ('repository_id', 'repository', 'base')): raise github.Unavailable('Repository or target branch changed.')
                if a.get('github_connection',{}).get('revision') != op['connection']: raise github.Unavailable('Connection changed; review GitHub before creating a PR.')
                draft_pr.write_permissions(a, op['repository'])
                ref = github.call('GET', base + '/git/ref/heads/' + quote(op['branch'],safe=''),token=access)
                if ref.get('object',{}).get('sha') != op['commit']: raise github.Unavailable('Uploaded branch changed; review it on GitHub.')
                existing = github.call('GET', base + '/pulls?state=all&head=' + quote(op['repository'].split('/')[0]+':'+op['branch'],safe=''),token=access)
                if existing:
                    pr=existing[0]
                else:
                    if op.get('pr_uncertain'): raise github.Unavailable('Previous PR creation is unconfirmed. Check GitHub before retrying.')
                    op['pr_uncertain']=True; save()
                    pr=draft_pr.write(access,base,'/pulls',{'title':'GuDuu terminal changes','head':op['branch'],'base':op['base'],'draft':True,'body':'Reviewed terminal snapshot. Please review changes and checks before merging.'})
                number=pr.get('number')
                if type(number) is not int or number <= 0 or pr.get('head',{}).get('ref') != op['branch'] or pr.get('base',{}).get('ref') != op['base'] or pr.get('base',{}).get('repo',{}).get('id') != op['repository_id']: raise github.Unavailable('PR response is incomplete or changed.')
                op.update(pr_url='https://github.com/'+op['repository']+'/pull/'+str(number),pr_uncertain=False);save()
            elif op and op['state'] == 'uncertain':
                if op.get('stage') in ('blob','tree','commit'):
                    op.update(state='abandoned',notice='No branch write was attempted. Prepare and review a fresh snapshot to retry.');save()
                access, base, _ = github.authorize(a, op['repository'])
                if op.get('stage') == 'branch':
                    refs = github.call('GET', base + '/git/matching-refs/heads/' + quote(op['branch'], safe=''), token=access)
                    if any(v['ref'] == 'refs/heads/' + op['branch'] and v['object']['sha'] == op['commit'] for v in refs):
                        op.update(state='completed', url='https://github.com/' + op['repository'] + '/tree/' + op['branch'], notice='已核對原分支上傳成功，沒有重複提交。'); save()
        except github.Unavailable as exc:
            return {'terminal_upload': {'operation': projection(op), 'notice': str(exc)}}
        account()
        return {'terminal_upload': {'operation': projection(op)}}
