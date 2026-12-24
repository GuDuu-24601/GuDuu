# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic provider fixtures; never evidence of a live AI review."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from guduu_editions.interfaces import TurnResult
from guduu_node_org import schema
from guduu_node_org.service import OrgError
from guduu_node_org.workspace_task_review import WorkspaceTaskReview
from test_workspace_task_run import runner, act
from test_workspace_task_planner import planner
from test_workspace_channel_task import task, change
from test_workspace_channel_archive import archive
from test_workspace import linked


@pytest.fixture
def review(runner):
    r,t,revision,_=runner
    act(runner,'start')
    run=act(runner,'advance')['run']
    service=WorkspaceTaskReview(r)
    calls=[]
    def provider(selected,room,context):
        def complete(messages,tools):
            payload=json.loads(messages[1].content)
            calls.append((payload,tools))
            artifact=payload['delivery']['artifacts'][0]
            return TurnResult(text=json.dumps(dict(version=1,input_digest=payload['input_digest'],
                summary='Fixture advisory review',findings=[dict(artifact_id=artifact['id'],step_index=0,
                    severity='warning',issue='Fixture missing evidence',suggestion='Add supporting evidence')])) )
        return SimpleNamespace(complete_with_tools=complete)
    r.planner.settings.review_provider=provider
    return service,t,revision,run,calls


def prepare(f,mode='auto',model=''):
    s,t,revision,run,_=f
    return s.prepare('test-token',t[3][5],t[1],revision,run['version'],mode,model)


def generate(f,confirmation=None):
    s,t,_,_,_=f
    return s.generate('test-token',t[3][5],t[1],confirmation or prepare(f),consent=True)


def row(f):
    s,t,revision,_,_=f
    with s.engine.connect() as conn:
        return dict(s._row(conn,t[3][5],t[1],revision))


def test_review_is_independent_persisted_advice_not_acceptance(review):
    s,t,_,_,calls=review
    confirmation=prepare(review)
    assert not calls and 'secret' not in str(confirmation)
    result=generate(review,confirmation)['review']
    assert result['status']=='succeeded' and result['result']['findings']
    assert result['mode']=='auto' and len(calls)==1 and calls[0][1]==[]
    assert s.tasks.read('test-token',t[3][5],t[1])['task']['status']=='in_progress'
    restored=WorkspaceTaskReview(s.runner).read('test-token',t[3][5],t[1])['review']
    assert restored==result
    with pytest.raises(OrgError):generate(review,confirmation)
    assert len(calls)==1
    # The independent reviewer may read but may not launch the owner's review.
    t[3][2][0]=t[3][4](t[5]['reviewer'])
    assert s.read('test-token',t[3][5],t[1])['review']['result']==result['result']
    with pytest.raises(OrgError):prepare(review)


@pytest.mark.parametrize('field,value',[('input_digest','0'*64),('selection_revision','0'*32),
    ('run_version','0'*32),('revision','0'*32),('model','other'),('mode','invalid')])
def test_stale_confirmation_never_calls_or_reserves(review,field,value):
    s,t,revision,_,calls=review
    confirmation=prepare(review)
    confirmation[field]=value
    with pytest.raises(OrgError):generate(review,confirmation)
    assert not calls
    with s.engine.connect() as conn:assert s._row(conn,t[3][5],t[1],revision) is None


def test_consent_required_and_manual_scope_is_restricted(review):
    s,t,_,_,calls=review
    confirmation=prepare(review)
    with pytest.raises(OrgError):s.generate('test-token',t[3][5],t[1],confirmation)
    with pytest.raises(OrgError):prepare(review,'manual','unavailable')
    manual=prepare(review,'manual',confirmation['model'])
    assert manual['selection_revision']!=confirmation['selection_revision'] and not calls
    assert generate(review,manual)['review']['mode']=='manual'


@pytest.mark.parametrize('case',['timeout','invalid','tools','approval','duplicate','stale_digest','bad_reference'])
def test_bad_or_uncertain_response_cannot_be_replayed(review,case):
    s,t,_,_,calls=review
    confirmation=prepare(review)
    base=s.settings.review_provider
    def provider(*args):
        valid=base(*args)
        def complete(messages,tools):
            result=valid.complete_with_tools(messages,tools)
            if case=='timeout':raise TimeoutError('NEVER-ECHO')
            if case=='invalid':return TurnResult(text='not JSON')
            if case=='tools':return TurnResult(text=result.text,tool_calls=[object()])
            if case=='duplicate':return TurnResult(text=result.text[:-1]+',"version":1}')
            data=json.loads(result.text)
            if case=='approval':data['approved']=True
            if case=='stale_digest':data['input_digest']='0'*64
            if case=='bad_reference':data['findings'][0]['artifact_id']='0'*32
            return TurnResult(text=json.dumps(data))
        return SimpleNamespace(complete_with_tools=complete)
    s.settings.review_provider=provider
    with pytest.raises(OrgError) as caught:generate(review,confirmation)
    assert 'NEVER-ECHO' not in str(caught.value)
    assert row(review)['status']=='uncertain' and row(review)['result']==''
    with pytest.raises(OrgError):generate(review,confirmation)
    assert len(calls)==1


@pytest.mark.parametrize('case',['member','config','task','delivery','late','recovered'])
def test_changed_scope_discards_provider_output(review,case):
    s,t,revision,run,calls=review
    base=s.settings.review_provider
    def provider(*args):
        valid=base(*args)
        def complete(messages,tools):
            value=valid.complete_with_tools(messages,tools)
            if case=='member':t[2][3]['event_id']='$changed'
            if case=='config':
                current=s.settings.read('test-token',t[3][5])
                s.settings.save('test-token',t[3][5],current['revision'],'disabled','','','')
            if case=='task':change(t,'block','Synthetic stop during review')
            if case=='delivery':
                with s.engine.begin() as conn:
                    conn.execute(update(schema.workspace_task_run).where(*s.runner._where(t[3][5],t[1],revision)).values(version='0'*32))
            if case in ('late','recovered'):
                original=s.clock
                s.clock=lambda:original()+61
            if case=='recovered':assert s.read('test-token',t[3][5],t[1])['review']['status']=='uncertain'
            return value
        return SimpleNamespace(complete_with_tools=complete)
    s.settings.review_provider=provider
    with pytest.raises(OrgError):generate(review)
    assert row(review)['status']==('uncertain' if case=='recovered' else 'discarded')
    assert row(review)['result']=='' and len(calls)==1


def test_stale_running_is_persisted_once_and_not_retried(review):
    s,t,_,_,calls=review
    base=s.settings.review_provider
    def provider(*args):
        valid=base(*args)
        def complete(messages,tools):
            valid.complete_with_tools(messages,tools)
            raise KeyboardInterrupt()  # Process termination is not an ordinary caught provider error.
        return SimpleNamespace(complete_with_tools=complete)
    s.settings.review_provider=provider
    with pytest.raises(KeyboardInterrupt):generate(review)
    assert row(review)['status']=='running'
    now=s.clock()
    s.clock=lambda:now+61
    first=s.read('test-token',t[3][5],t[1])['review']
    assert first['status']=='uncertain'
    assert s.read('test-token',t[3][5],t[1])['review']['version']==first['version']
    with pytest.raises(OrgError):generate(review)
    assert len(calls)==1




def test_platform_review_choice_is_independent_and_stable(review):
    s,t,revision,_,calls=review
    catalog=dict(catalog_available=True,platform_revision='c'*32,
        platform_models=[dict(id='planner',name='Planner'),dict(id='checker',name='Checker')])
    s.settings.catalog=SimpleNamespace(read=lambda:catalog)
    # Candidate capability only, never a real platform adapter or proof.
    s.settings.platform_factory=SimpleNamespace(reviews_enabled=True)
    with s.engine.begin() as conn:
        conn.execute(update(schema.workspace_ai_settings).values(mode='platform',model='',secret=''))
    first=prepare(review)
    catalog['platform_models'].reverse()
    assert prepare(review)==first and not calls
    manual=prepare(review,'manual','checker')
    assert manual['model']=='checker'
    catalog['platform_models']=[dict(id='planner',name='Planner')]
    with pytest.raises(OrgError):generate(review,manual)
    assert not calls


def test_preparation_rejects_large_complete_delivery_without_truncating(review):
    import hashlib
    s,t,revision,_,calls=review
    with s.engine.begin() as conn:
        current=s.runner._row(conn,t[3][5],t[1],revision)
        doc=json.loads(current['document'])
        # One valid 10k astral-character document exceeds the 45k request only
        # when combined with a valid long goal; bounds remain independently valid.
        artifact=doc['steps'][0]['artifact']
        artifact['content']='😀'*10000
        artifact['sha256']=hashlib.sha256(artifact['content'].encode()).hexdigest()
        conn.execute(update(schema.workspace_task_run).where(*s.runner._where(t[3][5],t[1],revision)).values(document=json.dumps(doc)))
    original=s.runner._review_source
    def extended(*args):
        source=original(*args)
        source['source']['goal']='😀'*2000
        from guduu_contracts.ai_review import input_digest
        source['input_digest']=input_digest(source['source'])
        return source
    s.runner._review_source=extended
    with pytest.raises(OrgError) as caught:prepare(review)
    assert caught.value.code=='TASK_RUN_CONTEXT_LIMIT' and not calls


def test_historical_review_survives_task_transition_without_replay(review):
    s,t,revision,_,calls=review
    result=generate(review)['review']
    change(t,'submit','Fixture delivery for separate human review')
    assert s.read('test-token',t[3][5],t[1])['review'] is None
    assert s.read('test-token',t[3][5],t[1],revision)['review']==result
    t[3][2][0]=t[3][4](t[5]['reviewer'])
    assert s.read('test-token',t[3][5],t[1],revision)['review']==result
    assert s.flow('test-token',t[3][5],t[1])['flow']['next_action']=='human_review'
    assert len(calls)==1
    # Historical identifiers cannot escape the channel/organization scope.
    with pytest.raises(OrgError):s.read('test-token',t[3][5],'!other:test',revision)
    with pytest.raises(OrgError):s.read('test-token',t[3][5],t[1],'invalid')


def test_coordination_uses_saved_facts_without_new_model_calls(review):
    s,t,_,_,calls=review
    flow=s.flow('test-token',t[3][5],t[1])['flow']
    assert flow['next_action']=='review' and flow['document']['completed']==1 and not calls
    generate(review)
    assert s.flow('test-token',t[3][5],t[1])['flow']['next_action']=='submit'
    assert len(calls)==1
