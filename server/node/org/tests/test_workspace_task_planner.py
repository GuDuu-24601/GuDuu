# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
from types import SimpleNamespace
import pytest
from sqlalchemy import select
from guduu_editions.interfaces import TurnResult
from guduu_node_org.workspace_ai_settings import WorkspaceAISettings
from guduu_node_org.workspace_task_planner import WorkspaceTaskPlanner
from guduu_node_org.service import OrgError
from guduu_node_org import schema
from test_workspace import linked
from test_workspace_channel_archive import archive
from test_workspace_channel_task import task, change

PLAN=dict(summary='Suggested inspection',steps=[dict(title='Check equipment',output='Report')],questions=[])

@pytest.fixture
def planner(task):
    tasks,channel,child,linked,client,definition=task
    calls=[]
    class Factory:
        def supports(self, endpoint): return endpoint=='https://model.example/v1'
        def __call__(self, endpoint, model, key):
            assert key=='fixture-key' and model=='model-a'
            def complete(messages, tools):
                calls.append((messages, tools))
                return TurnResult(text=json.dumps(PLAN))
            return SimpleNamespace(complete_with_tools=complete)
    settings=WorkspaceAISettings(linked[0],b'k'*32,model_factory=Factory())
    settings.save('test-token',linked[5],'','custom','https://model.example/v1','model-a','fixture-key')
    result=change(task,'create')
    return WorkspaceTaskPlanner(tasks,settings),task,result['task']['revision'],calls


def generate(planner):
    p,t,r,_=planner
    with p.engine.connect() as conn:
        ai_revision=conn.execute(select(schema.workspace_ai_settings.c.revision)).scalar_one()
    return p.generate('test-token',t[3][5],t[1],r,ai_revision)


def test_generates_only_goal_and_acceptance_once(planner):
    p,t,r,calls=planner
    result=generate(planner)
    assert result['run']['plan']==PLAN
    assert p.tasks.read('test-token',t[3][5],t[1])['task']['status']=='draft'
    assert generate(planner)==result and len(calls)==1
    assert calls[0][1]==[]
    assert json.loads(calls[0][0][1].content)=={k:t[5][k] for k in ('goal','acceptance')}
    assert 'fixture-key' not in str(calls) and 'test-token' not in str(calls)


@pytest.mark.parametrize('case',['reviewer','encrypted','blocked','disabled','platform'])
def test_no_inference_without_authority_or_configuration(planner,case):
    p,t,r,calls=planner
    if case=='reviewer': t[3][2][0]=t[3][4](t[5]['reviewer'])
    elif case=='encrypted': t[2].append(dict(type='m.room.encryption',state_key='',event_id='$encryption',content={'algorithm':'x'}))
    elif case=='blocked': change(t,'start');change(t,'block','waiting')
    elif case=='platform':
        from sqlalchemy import update
        with p.engine.begin() as conn:conn.execute(update(schema.workspace_ai_settings).values(mode='platform'))
    else:
        saved=p.settings.read('test-token',t[3][5])
        p.settings.save('test-token',t[3][5],saved['revision'],'disabled','','','')
    with pytest.raises(OrgError):generate(planner)
    assert calls==[]


@pytest.mark.parametrize('case',['timeout','invalid','tools','settings-changed','task-changed','member-changed'])
def test_uncertain_or_changed_result_never_replayed(planner,case):
    p,t,r,calls=planner
    def provider(row,room):
        def complete(messages,tools):
            calls.append(True)
            if case=='timeout':raise TimeoutError('private upstream error')
            if case=='invalid':return TurnResult(text='not json')
            if case=='tools':return TurnResult(text=json.dumps(PLAN),tool_calls=[object()])
            if case=='settings-changed':
                saved=p.settings.read('test-token',room)
                p.settings.save('test-token',room,saved['revision'],'disabled','','','')
            if case=='task-changed':change(t,'start')
            if case=='member-changed':t[2][3]['event_id']='$new-membership'
            return TurnResult(text=json.dumps(PLAN))
        return SimpleNamespace(complete_with_tools=complete)
    p.settings.planning_provider=provider
    with pytest.raises(OrgError):generate(planner)
    with p.engine.connect() as conn:
        row=conn.execute(select(schema.workspace_task_plan)).mappings().one()
    assert row['plan']=='' and row['status'] in ('uncertain','discarded')
    try:generate(planner)
    except OrgError:pass
    assert len(calls)==1




def test_confirmed_configuration_cannot_silently_change(planner):
    p,t,r,calls=planner
    with pytest.raises(OrgError,match='TASK_CHANGED'):
        p.generate('test-token',t[3][5],t[1],r,'0'*32)
    assert not calls


def test_duplicate_during_running_does_not_create_second_request(planner):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    p,t,r,calls=planner
    entered,release=Event(),Event()
    def provider(row,room):
        def complete(messages,tools):
            calls.append(True);entered.set()
            assert release.wait(5)
            return TurnResult(text=json.dumps(PLAN))
        return SimpleNamespace(complete_with_tools=complete)
    p.settings.planning_provider=provider
    with ThreadPoolExecutor(max_workers=1) as pool:
        first=pool.submit(generate,planner)
        try:
            assert entered.wait(5)
            duplicate=generate(planner)
            assert duplicate['run']['status']=='running'
            assert len(calls)==1
        finally:release.set()
        assert first.result()['run']['status']=='succeeded'






def test_manual_choice_is_persisted_and_used_in_confirmation(planner):
    p,t,r,calls=planner
    room=t[3][5]
    before=p.read('test-token',room,t[1])
    assert before['choice']['mode']=='auto'
    saved=p.save_choice('test-token',room,t[1],r,'','manual','model-a')
    assert not calls and saved['choice']['mode']=='manual'
    assert saved['ai_revision'] != before['ai_revision']
    with pytest.raises(OrgError,match='TASK_CHANGED'):
        p.generate('test-token',room,t[1],r,before['ai_revision'])
    result=p.generate('test-token',room,t[1],r,saved['ai_revision'])
    assert result['run']['plan']==PLAN and len(calls)==1
    with pytest.raises(OrgError,match='TASK_PLAN_STATE'):
        p.save_choice('test-token',room,t[1],r,saved['choice']['revision'],'auto','')


def test_choice_conflict_scope_and_membership(planner):
    p,t,r,calls=planner
    room=t[3][5]
    with pytest.raises(OrgError):p.save_choice('test-token',room,t[1],r,'','manual','unconfigured')
    assert p.read('test-token',room,t[1])['choice']['revision']==''
    saved=p.save_choice('test-token',room,t[1],r,'','manual','model-a')
    with pytest.raises(OrgError,match='TASK_CHANGED'):p.save_choice('test-token',room,t[1],r,'','auto','')
    t[3][2][0]=t[3][4](t[5]['reviewer'])
    with pytest.raises(OrgError,match='FORBIDDEN'):p.save_choice('test-token',room,t[1],r,saved['choice']['revision'],'auto','')
    assert not calls


def test_platform_pool_auto_is_stable_manual_is_exact_and_withdrawal_stops(planner):
    from sqlalchemy import update
    p,t,r,calls=planner
    room=t[3][5]
    catalog=dict(catalog_available=True,platform_models=[dict(id='a',name='A'),dict(id='b',name='B'),dict(id='unsupported',name='Unsupported',planning_available=False)])
    p.settings.catalog=SimpleNamespace(read=lambda:catalog)
    with p.engine.begin() as conn:conn.execute(update(schema.workspace_ai_settings).values(mode='platform',model='',secret=''))
    context=dict(channel=t[1],revision=r)
    with p.engine.connect() as conn:
        first=p.settings._selected_row(conn,room,context)
        catalog['platform_models'].reverse()
        assert p.settings._selected_row(conn,room,context)['model']==first['model']
        assert first['model'] in {'a','b'}
    saved=p.save_choice('test-token',room,t[1],r,'','manual','b')
    with p.engine.connect() as conn:assert p.settings._selected_row(conn,room,context)['model']=='b'
    catalog['platform_models']=[dict(id='a',name='A')]
    with p.engine.connect() as conn:
        with pytest.raises(OrgError):p.settings._selected_row(conn,room,context)
    assert not calls


