# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import pytest
from guduu_edition_global.github_delivery import GitHubTarget,DeliveryUnavailable

@pytest.fixture
def fixture():
    config=dict(id='github',repository='example/private',repository_id=123,base_branch='main',branch_prefix='guduu',version='v1',token_file='/private/not-read')
    bundle=dict(id='1'*32,base='a'*40,base_tree='b'*40,tree='c'*40,commit='d'*40,date='2026-10-08T00:00:00Z',message='Review\n',changes=[dict(path='index.html',mode='100644',type='blob',content='safe')])
    refs={'main':bundle['base']};calls=[];prs=[]
    class Transport:
        def request(self,method,path,data=None):
            calls.append((method,path,data))
            if method=='GET' and path=='/repos/example/private':return dict(id=123,full_name='example/private',private=True,archived=False)
            if '/git/ref/heads/' in path:
                from urllib.parse import unquote
                branch=unquote(path.split('/git/ref/heads/')[1]);sha=refs.get(branch)
                return dict(ref='refs/heads/'+branch,object=dict(type='commit',sha=sha)) if sha else None
            if method=='GET' and '/git/commits/' in path:return dict(sha=bundle['base'],tree=dict(sha=bundle['base_tree']))
            if path.endswith('/git/trees'):return dict(sha=bundle['tree'])
            if path.endswith('/git/commits'):return dict(sha=bundle['commit'])
            if path.endswith('/git/refs'):
                branch=data['ref'].removeprefix('refs/heads/');assert branch not in refs;refs[branch]=data['sha'];return dict(ref=data['ref'],object=dict(sha=data['sha']))
            if method=='GET' and '/pulls?' in path:return list(prs)
            if path.endswith('/pulls'):
                assert data['draft'] is True and data['maintainer_can_modify'] is False
                item=dict(number=7,html_url='https://github.com/example/private/pull/7',draft=True,state='open',body=data['body'],head=dict(ref=data['head'],sha=bundle['commit'],repo=dict(id=123)),base=dict(ref='main',repo=dict(id=123)))
                prs.append(item);return item
            raise AssertionError(path)
    transport=Transport();target=GitHubTarget(config,transport)
    value=dict(target=target.describe(),bundle=bundle,branch=target.branch(bundle['id']),title='Review')
    return target,value,refs,calls,prs

def test_new_branch_then_separate_draft_and_read_only_recovery(fixture):
    target,value,refs,calls,prs=fixture
    assert target.publish(value)==dict(status='branch_created')
    assert not prs and refs['main']=='a'*40
    assert target.open_pr(value)['status']=='draft_pr'
    before=len([c for c in calls if c[0]=='POST'])
    assert target.inspect(value,pr_expected=True)['pr']['number']==7
    assert target.open_pr(value)['status']=='draft_pr'
    assert len([c for c in calls if c[0]=='POST'])==before
    assert not any(c[0] in {'PATCH','DELETE','PUT'} for c in calls)

@pytest.mark.parametrize('case',['base','branch','renamed','public'])
def test_conflicts_or_repository_identity_change_never_write(fixture,case):
    target,value,refs,calls,prs=fixture
    if case=='base':refs['main']='e'*40
    if case=='branch':refs[value['branch']]='e'*40
    if case in {'renamed','public'}:
        original=target.transport.request
        def request(method,path,data=None):
            result=original(method,path,data)
            if path==target.root:result['id' if case=='renamed' else 'private']=999 if case=='renamed' else False
            return result
        target.transport.request=request
        with pytest.raises(DeliveryUnavailable):target.publish(value)
    else:assert target.publish(value)['status']=='conflict'
    assert not any(c[0]=='POST' for c in calls)

def test_branch_response_loss_is_read_only_and_missing_stays_unknown(fixture):
    target,value,refs,calls,prs=fixture;original=target.transport.request
    def lost(method,path,data=None):
        result=original(method,path,data)
        if path.endswith('/git/refs'):raise TimeoutError()
        return result
    target.transport.request=lost
    with pytest.raises(TimeoutError):target.publish(value)
    before=len(calls)
    assert target.inspect(value,pr_expected=False)['status']=='branch_created'
    assert all(c[0]=='GET' for c in calls[before:])
    assert target.inspect(value,pr_expected=True)['status']=='pr_uncertain'

def test_pr_mismatch_or_changed_branch_never_claims_success(fixture):
    target,value,refs,calls,prs=fixture;target.publish(value);target.open_pr(value)
    prs[0]['head']['sha']='e'*40
    with pytest.raises(DeliveryUnavailable):target.inspect(value,pr_expected=True)
    refs[value['branch']]='f'*40
    assert target.inspect(value,pr_expected=True)['status']=='conflict'
