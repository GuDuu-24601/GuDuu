# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Reviewed workspace changes to one new draft PR. Never merge or deploy."""
import base64
import re
from urllib.parse import quote
from guduu_personal.connectors import github_connection as github
from guduu_personal.terminal import draft_pr


def publish(app,actor,account,row,body,export):
    from guduu_personal.terminal.cloud_coding import CodingError
    if body.get('consent') is not True or type(body.get('sha256'))!=str or not re.fullmatch('[a-f0-9]{32}',body.get('request','')):raise CodingError('INVALID_REQUEST')
    if export['sha256']!=body['sha256']:raise CodingError('CHANGES_CHANGED')
    if not export['files'] and not export['deleted']:raise CodingError('NO_CHANGES')
    if len(export['files'])+len(export['deleted'])>100:raise CodingError('PUBLISH_FILE_LIMIT')
    access,base,_=github.authorize(account,row['repository'])
    draft_pr.write_permissions(account,row['repository'])
    meta=github.call('GET',base,token=access);target=meta['default_branch']
    ref=github.call('GET',base+'/git/ref/heads/'+quote(target,safe=''),token=access)
    if ref['object']['sha']!=row['commit']:raise CodingError('REPOSITORY_BASE_CHANGED')
    commit=github.call('GET',base+'/git/commits/'+row['commit'],token=access)
    tree=[];size=0
    for path,item in export['files'].items():
        raw=base64.b64decode(item['content']);size+=len(raw)
        if size>5*1024*1024:raise CodingError('PUBLISH_SIZE_LIMIT')
        try:text=raw.decode('utf-8')
        except UnicodeDecodeError:raise CodingError('BINARY_EXPORT_REQUIRED') from None
        if path.startswith('.github/workflows/') or path.split('/')[-1].startswith('.env'):raise CodingError('REVIEW_PROTECTED_FILE')
        tree.append(dict(path=path,mode=item.get('mode','100644'),type='blob',content=text))
    for path in export['deleted']:
        if path.startswith('.github/workflows/') or path.split('/')[-1].startswith('.env'):raise CodingError('REVIEW_PROTECTED_FILE')
        tree.append(dict(path=path,mode='100644',type='blob',sha=None))
    branch='guduu/workspace-'+body['request'][:20]
    with app.database() as c:
        a=app.account(c,actor);w=next(w for w in a['coding_workspaces'] if w['id']==row['id'])
        existing=w.get('publication')
        if existing:
            if existing.get('sha256')!=export['sha256']:raise CodingError('PUBLICATION_ALREADY_SUBMITTED')
            if existing.get('url'):return {'url':existing['url'],'state':'published'}
            # A failed connection may follow a successful GitHub write. Consult the
            # existing PR only; never repeat tree/commit/ref/PR mutations.
            branch=existing['branch']
        else:
            w['publication']=dict(request=body['request'],sha256=export['sha256'],branch=branch,state='submitted')
            app.save(c,actor,a)
    if existing:
        prs=github.call('GET',base+'/pulls?state=all&head='+quote(meta['owner']['login']+':'+branch,safe=''),token=access)
        found=next((p for p in prs if p.get('head',{}).get('ref')==branch),None)
        if not found:raise CodingError('PUBLICATION_UNCERTAIN')
        return {'url':found['html_url'],'state':'published'}
    try:
        newtree=draft_pr.write(access,base,'/git/trees',{'base_tree':commit['tree']['sha'],'tree':tree})
        newcommit=draft_pr.write(access,base,'/git/commits',{'message':'GuDuu: reviewed cloud workspace changes','tree':newtree['sha'],'parents':[row['commit']]})
        draft_pr.write(access,base,'/git/refs',{'ref':'refs/heads/'+branch,'sha':newcommit['sha']})
        pr=draft_pr.write(access,base,'/pulls',{'title':'GuDuu: cloud workspace changes','head':branch,'base':target,'draft':True,
            'body':'Changes exported from the owner-reviewed GuDuu cloud workspace.\n\nReview the actual terminal checks and diff before merging. Creating this draft does not assert that tests passed.'})
        if pr.get('draft') is not True or pr.get('head',{}).get('sha')!=newcommit['sha']:raise CodingError('PUBLICATION_UNCERTAIN')
        with app.database() as c:
            a=app.account(c,actor);w=next(w for w in a['coding_workspaces'] if w['id']==row['id'])
            w['publication'].update(url=pr['html_url'],state='published',commit=newcommit['sha']);app.save(c,actor,a)
        return {'url':pr['html_url'],'state':'published'}
    except Exception:raise CodingError('PUBLICATION_UNCERTAIN') from None
