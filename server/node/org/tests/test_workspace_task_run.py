# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import uuid
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from guduu_editions.interfaces import TurnResult
from guduu_node_org import schema
from guduu_node_org.service import OrgError
from guduu_node_org.workspace_task_run import WorkspaceTaskRun
from test_workspace_task_planner import planner, generate
from test_workspace import linked
from test_workspace_channel_archive import archive
from test_workspace_channel_task import task, change


@pytest.fixture
def runner(planner):
    p,t,_,calls=planner
    generated=generate(planner)
    current=p.tasks.read('test-token',t[3][5],t[1])['task']
    saved=p.tasks.change('test-token',t[3][5],t[1],'edit_plan',current['revision'],str(uuid.uuid4()),
        {'plan':{'summary':'Working plan','steps':[{'title':'Confirmed step','output':'Document'}],'questions':[]}})['task']
    p.tasks.change('test-token',t[3][5],t[1],'confirm_plan',saved['revision'],str(uuid.uuid4()),{'plan_version':saved['work_plan']['version']})
    revision=change(t,'start')['task']['revision']
    def provider(selected,room):
        def complete(messages,tools):
            calls.append((messages,tools))
            return TurnResult(text=json.dumps(dict(title='Draft report',content='Review these assumptions.')))
        return SimpleNamespace(complete_with_tools=complete)
    p.settings.planning_provider=provider
    return WorkspaceTaskRun(p),t,revision,calls


def act(fixture, action, version=None):
    r,t,revision,_=fixture
    if version is None:
        row=r.read('test-token',t[3][5],t[1])['run']
        version=row['version'] if row else ''
    selection = r.read('test-token',t[3][5],t[1]).get('choice') if action == 'start' else None
    return r.change('test-token',t[3][5],t[1],revision,version,action, (selection.get('selection_revision') or None) if selection else None)


def test_document_delivered_without_self_acceptance(runner):
    r,t,_,calls=runner
    started=act(runner,'start')
    assert len(calls)==1 and started['run']['status']=='ready'
    result=act(runner,'advance')
    assert result['run']['status']=='completed'
    assert result['run']['steps'][0]['artifact']['title']=='Draft report'
    assert r.tasks.read('test-token',t[3][5],t[1])['task']['status']=='in_progress'
    with pytest.raises(OrgError):act(runner,'advance',started['run']['version'])
    assert len(calls)==2 and calls[-1][1]==[]
    assert 'fixture-key' not in str(calls) and 'test-token' not in str(calls)


def test_pause_resume_cancel_do_not_call_model(runner):
    *_,calls=runner
    act(runner,'start')
    assert act(runner,'pause')['run']['status']=='paused'
    with pytest.raises(OrgError):act(runner,'advance')
    assert act(runner,'resume')['run']['status']=='ready'
    assert act(runner,'cancel')['run']['status']=='cancelled'
    with pytest.raises(OrgError):act(runner,'resume')
    assert len(calls)==1


@pytest.mark.parametrize('case',['timeout','invalid','tools','member','settings','cancel','pause'])
def test_failed_or_late_output_is_not_delivered_or_replayed(runner,case):
    r,t,_,calls=runner
    act(runner,'start')
    def provider(selected,room):
        def complete(messages,tools):
            calls.append(True)
            if case=='timeout':raise TimeoutError()
            if case=='invalid':return TurnResult(text='bad')
            if case=='tools':return TurnResult(text='{}',tool_calls=[object()])
            if case=='member':t[2][3]['event_id']='$changed'
            if case=='settings':
                saved=r.planner.settings.read('test-token',room)
                r.planner.settings.save('test-token',room,saved['revision'],'disabled','','','')
            if case=='cancel':act(runner,'cancel')
            if case=='pause':act(runner,'pause')
            return TurnResult(text=json.dumps(dict(title='Late',content='Must not appear')))
        return SimpleNamespace(complete_with_tools=complete)
    r.planner.settings.planning_provider=provider
    with pytest.raises(OrgError):act(runner,'advance')
    with r.engine.connect() as conn:
        row=conn.execute(select(schema.workspace_task_run)).mappings().one()
    assert 'Must not appear' not in row['document']
    assert row['status'] in ('uncertain','discarded','cancelled','paused')
    with pytest.raises(OrgError):act(runner,'advance')
    assert len(calls)==2


def test_recreated_runner_reads_stale_step_as_uncertain_without_replay(runner):
    from sqlalchemy import update
    r,t,revision,calls=runner
    act(runner,'start')
    with r.engine.begin() as conn:
        row=conn.execute(select(schema.workspace_task_run)).mappings().one()
        data=json.loads(row['document']);data['steps'][0]['status']='running'
        conn.execute(update(schema.workspace_task_run).values(status='running',document=json.dumps(data),updated_at=int(r.clock())-61))
    recovered=WorkspaceTaskRun(r.planner)
    result=recovered.read('test-token',t[3][5],t[1])['run']
    assert result['status']=='uncertain' and result['steps'][0]['status']=='uncertain'
    recovered.read('test-token',t[3][5],t[1])
    with r.engine.connect() as conn:
        stored = conn.execute(select(schema.workspace_task_run)).mappings().one()
        notices = conn.execute(select(schema.workspace_task_notification).where(
            schema.workspace_task_notification.c.kind == 'uncertain')).mappings().all()
    assert stored['status'] == 'uncertain'
    assert len(notices) == 1 and notices[0]['recipient'] == t[5]['owner']
    assert notices[0]['revision'] == revision
    with pytest.raises(OrgError):recovered.change('test-token',t[3][5],t[1],revision,result['version'],'advance')
    paused=act(runner,'pause')
    assert paused['run']['steps'][0]['status']=='uncertain'
    with pytest.raises(OrgError):act(runner,'resume')
    assert len(calls)==1


def test_model_disabled_does_not_prevent_owner_from_stopping(runner):
    r,t,_,calls=runner
    act(runner,'start')
    saved=r.planner.settings.read('test-token',t[3][5])
    r.planner.settings.save('test-token',t[3][5],saved['revision'],'disabled','','','')
    result=r.read('test-token',t[3][5],t[1])
    assert result['available'] is False and result['can_control'] is True
    assert act(runner,'cancel')['run']['status']=='cancelled'
    assert len(calls)==1




def test_historical_artifact_survives_submission_for_review(runner):
    r,t,revision,_=runner
    act(runner,'start');act(runner,'advance')
    change(t,'submit','Draft is ready for review')
    result=r.read('test-token',t[3][5],t[1])
    assert result['available'] is False and result['run'] is None
    assert result['history'][0]['revision']==revision
    assert result['history'][0]['steps'][0]['artifact']['title']=='Draft report'


@pytest.mark.parametrize('case',['reviewer','encrypted','blocked','changed-plan','questions'])
def test_start_denied_without_current_owner_and_usable_plan(runner,case):
    from sqlalchemy import update
    r,t,_,calls=runner
    if case=='reviewer':t[3][2][0]=t[3][4](t[5]['reviewer'])
    elif case=='encrypted':t[2].append(dict(type='m.room.encryption',state_key='',event_id='$encryption',content={'algorithm':'x'}))
    elif case=='blocked':change(t,'block','waiting')
    else:
        with r.engine.begin() as conn:
            row=conn.execute(select(schema.workspace_channel_task)).mappings().one()
            definition=json.loads(row['definition'])
            if case=='questions':definition['work_plan']['questions']=['Which document?']
            else:definition['work_plan']['steps'][0]['output']='Changed after confirmation'
            conn.execute(update(schema.workspace_channel_task).values(definition=json.dumps(definition)))
    with pytest.raises(OrgError):act(runner,'start')
    assert len(calls)==1


def test_artifact_provenance_download_and_scope(runner):
    r,t,revision,_=runner
    act(runner,'start');result=act(runner,'advance')
    artifact=result['run']['steps'][0]['artifact']
    assert artifact['task_revision']==revision and artifact['plan_version']==result['run']['plan_version']
    assert artifact['step_index']==0 and artifact['usage'] is None
    assert artifact['model']==result['run']['model']
    assert r.artifact('test-token',t[3][5],t[1],artifact['id'])==artifact
    with pytest.raises(OrgError):r.artifact('test-token',t[3][5],t[1],'a'*32)
    t[2][3]['content']['membership']='leave'
    with pytest.raises(OrgError):r.artifact('test-token',t[3][5],t[1],artifact['id'])


def test_platform_planning_adapter_is_never_used_for_documents(runner):
    r,t,_,calls=runner
    original=r.planner.settings._selected_row
    r.planner.settings._selected_row=lambda *args, **kwargs:dict(original(*args, **kwargs),mode='platform')
    assert r.read('test-token',t[3][5],t[1])['available'] is False
    with pytest.raises(OrgError,match='TASK_RUN_UNAVAILABLE'):act(runner,'start')
    assert len(calls)==1



def test_returned_delivery_can_be_revised_without_model_call_and_original_is_preserved(runner):
    r,t,revision,calls=runner
    act(runner,'start'); original=act(runner,'advance')['run']['steps'][0]['artifact']
    change(t,'submit','Review draft')
    t[3][2][0]=t[3][4](t[5]['reviewer']);change(t,'reject','Correct schedule')
    rejected_revision=r.tasks.read('test-token',t[3][5],t[1])['task']['revision']
    with pytest.raises(OrgError):
        r.revise('test-token',t[3][5],t[1],rejected_revision,original['id'],'Reviewer edit','Not allowed')
    t[3][2][0]=t[3][4](t[5]['owner'])
    fresh=r.tasks.read('test-token',t[3][5],t[1])['task']['revision']
    count=len(calls)
    result=r.revise('test-token',t[3][5],t[1],fresh,original['id'],'Corrected report','Corrected schedule')
    edited=result['run']['steps'][0]['artifact']
    assert edited['content']=='Corrected schedule' and edited['edited_by']==t[5]['owner']
    assert edited['source_artifact_id']==original['id'] and edited['task_revision']==fresh
    assert len(calls)==count
    assert r.artifact('test-token',t[3][5],t[1],original['id'])==original
    with pytest.raises(OrgError):r.revise('test-token',t[3][5],t[1],fresh,original['id'],'Again','No overwrite')
    change(t,'submit','Revised report')
    t[3][2][0]=t[3][4](t[5]['reviewer'])
    assert r.artifact('test-token',t[3][5],t[1],edited['id'])['content']=='Corrected schedule'
    change(t,'approve')


def test_provider_failure_records_owner_notification_without_replay(runner):
    from guduu_node_org.task_notifications import listing
    r,t,_,calls=runner
    act(runner,'start')
    attempts=[]
    def provider(*_):
        def complete(*_):
            attempts.append(1)
            raise TimeoutError('provider outcome unknown')
        return SimpleNamespace(complete_with_tools=complete)
    r.planner.settings.planning_provider=provider
    try:
        act(runner,'advance')
    except OrgError:
        pass
    assert r.read('test-token',t[3][5],t[1])['run']['status']=='uncertain'
    assert [n['kind'] for n in listing(r.tasks,'test-token',t[3][5])['items']].count('uncertain')==1
    with pytest.raises(OrgError):act(runner,'advance')
    assert len(attempts)==1
    t[3][2][0]=t[3][4](t[5]['reviewer'])
    assert 'uncertain' not in [n['kind'] for n in listing(r.tasks,'test-token',t[3][5])['items']]


def test_document_model_is_independent_and_locks_before_execution(runner):
    from sqlalchemy import update
    r,t,revision,calls = runner
    room=t[3][5]
    catalog=dict(catalog_available=True, platform_revision='c'*32,
        platform_models=[dict(id='planner',name='Planner'),dict(id='writer',name='Writer')])
    r.planner.settings.catalog=SimpleNamespace(read=lambda:catalog)
    r.planner.settings.platform_factory=SimpleNamespace(documents_enabled=True)
    with r.engine.begin() as conn:
        conn.execute(update(schema.workspace_ai_settings).values(mode='platform',model='',secret=''))
        conn.execute(schema.workspace_task_ai_choice.insert().values(namespace=r.tasks.service.namespace,
            server_name=r.tasks.verifier.server_name,room_id=room,channel=t[1],revision=revision,
            choice_revision='a'*32,mode='manual',model='planner'))
    result=r.save_choice('test-token',room,t[1],revision,'','manual','writer')
    assert result['choice']['selected']=='writer' and not result['choice']['inherited']
    with r.engine.connect() as conn:
        assert r.planner.settings._selected_row(conn,room,dict(channel=t[1],revision=revision))['model']=='planner'
    with pytest.raises(OrgError):r.save_choice('test-token',room,t[1],revision,'','auto','')
    with pytest.raises(OrgError):r.change('test-token',room,t[1],revision,'','start','0'*32)
    started=act(runner,'start')
    assert started['run']['model']=='writer' and len(calls)==1
    with pytest.raises(OrgError):r.save_choice('test-token',room,t[1],revision,result['choice']['revision'],'auto','')
    catalog['platform_models']=[dict(id='planner',name='Planner')]
    with pytest.raises(OrgError):act(runner,'advance')
    assert len(calls)==1


def test_document_choice_auto_and_owner_only(runner):
    r,t,revision,calls=runner
    room=t[3][5]
    result=r.save_choice('test-token',room,t[1],revision,'','auto','')
    assert result['choice']['selected']=='model-a'
    assert result['choice']['mode']=='auto' and len(calls)==1
    t[3][2][0]=t[3][4](t[5]['reviewer'])
    with pytest.raises(OrgError):r.save_choice('test-token',room,t[1],revision,result['choice']['revision'],'manual','model-a')
    assert len(calls)==1




def test_document_choice_read_without_organization_ai_config(runner):
    from sqlalchemy import delete
    r,t,_,_=runner
    with r.engine.begin() as conn:conn.execute(delete(schema.workspace_ai_settings))
    value=r.read('test-token',t[3][5],t[1])
    assert not value['available'] and value['choice']['selected']=='' and value['choice']['models']==[]


def test_review_source_binds_completed_delivery_without_model_call(runner):
    r,t,revision,calls=runner
    act(runner,'start')
    completed=act(runner,'advance')['run']
    before=len(calls)
    prepared=r.review_source('test-token',t[3][5],t[1],revision,completed['version'])
    assert prepared['source']['steps']==[{'title':'Confirmed step','output':'Document'}]
    assert prepared['source']['artifacts'][0]['content']=='Review these assumptions.'
    assert len(prepared['input_digest'])==64 and len(calls)==before
    assert r.tasks.read('test-token',t[3][5],t[1])['task']['status']=='in_progress'
    with pytest.raises(OrgError):
        r.review_source('test-token',t[3][5],t[1],revision,'0'*32)


@pytest.mark.parametrize('case',['incomplete','tampered','member','old_revision','reviewer'])
def test_review_source_rejects_untrusted_or_stale_delivery(runner,case):
    from sqlalchemy import update
    r,t,revision,_=runner
    act(runner,'start')
    run=r.read('test-token',t[3][5],t[1])['run']
    if case!='incomplete': run=act(runner,'advance')['run']
    if case=='tampered':
        with r.engine.begin() as conn:
            row=r._row(conn,t[3][5],t[1],revision)
            document=json.loads(row['document'])
            document['steps'][0]['artifact']['content']='changed'
            conn.execute(update(schema.workspace_task_run).where(*r._where(t[3][5],t[1],revision)).values(document=json.dumps(document)))
    if case=='member': t[2][3]['event_id']='$changed'
    if case=='old_revision': revision='f'*32
    if case=='reviewer': t[3][2][0]=t[3][4](t[5]['reviewer'])
    with pytest.raises(OrgError):
        r.review_source('test-token',t[3][5],t[1],revision,run['version'])


def test_review_source_rechecks_membership_after_reading_delivery(runner,monkeypatch):
    from guduu_contracts import ai_review
    r,t,revision,_=runner
    act(runner,'start')
    run=act(runner,'advance')['run']
    original=ai_review.validate_input
    def changed(value):
        checked=original(value)
        t[2][3]['event_id']='$changed-during-read'
        return checked
    monkeypatch.setattr(ai_review,'validate_input',changed)
    with pytest.raises(OrgError):
        r.review_source('test-token',t[3][5],t[1],revision,run['version'])
