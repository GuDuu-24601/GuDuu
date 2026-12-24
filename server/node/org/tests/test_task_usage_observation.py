# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from unittest.mock import MagicMock, Mock
from guduu_node_org import task_usage_observation as u
from guduu_node_org.channel_ai_agent import PersonalTaskAgent


def receipt(i=10,o=5,state='succeeded'):
    return {'state':state,'billing':'reported','usage':{'input_tokens':i,'output_tokens':o,'cached_input_tokens':0,'total_tokens':i+o}}

def data():
    d={};u.initialize(d);return d

def test_same_receipt_not_double_counted_and_unknown_resolved():
    d=data();u.record(d,'a',None,phase='execution');assert u.view(d)['unknown_receipts']==1
    u.record(d,'a',receipt(),phase='execution');u.record(d,'a',receipt(),phase='execution')
    v=u.view(d);assert v['known_total_tokens']==15 and v['reported_receipts']==1 and v['complete']

def test_conflicting_receipt_never_silently_replaces_known_usage():
    d=data();u.record(d,'a',receipt(),phase='execution');u.record(d,'a',receipt(20),phase='execution')
    v=u.view(d);assert v['known_total_tokens']==15 and v['unknown_receipts']==1 and not v['complete']

def test_budget_resume_uses_cumulative_receipt_without_double_selection():
    d=data();u.record(d,'a',receipt(3,2,'budget_paused'),phase='planning')
    u.record(d,'a',receipt(10,5),phase='planning')
    assert u.view(d)['known_total_tokens']==15 and u.view(d)['complete']

def test_planning_and_continuation_merge_once():
    plan=data();u.record(plan,'plan',receipt(),phase='planning');job=data()
    u.merge(job,plan);u.merge(job,plan);u.record(job,'execution',receipt(20),phase='execution')
    continuation=data();u.record(continuation,'continue',receipt(),phase='planning');u.merge(job,continuation)
    assert u.view(job)['known_total_tokens']==55 and u.view(job)['reported_receipts']==3

def test_legacy_totals_preserved_without_fabricated_split():
    d={'total_tokens':200};u.record(d,'new',receipt(),phase='execution')
    v=u.view(d);assert v['known_total_tokens']==215 and v['legacy_total_tokens']==200 and v['historical_gap'] and not v['complete']

def test_stopped_job_retains_late_usage_without_state_or_authorization_change():
    c=MagicMock();saved=data();saved.update(token='',pending=None)
    c.open.return_value=saved;a=PersonalTaskAgent(Mock(conversation=c))
    a.row=Mock(return_value={'id':'a'*32,'version':'stopped-revision','state':'stopped'})
    stale=data();a.record_usage('room','a'*32,'request',receipt(),'old-lease',stale)
    assert u.view(saved)['known_total_tokens']==15 and saved['token']=='' and saved['pending'] is None
    assert u.view(stale)['known_total_tokens']==0
    statement=c.engine.begin.return_value.__enter__.return_value.execute.call_args.args[0]
    assert 'SET document=' in str(statement)
    assert 'state=' not in str(statement)

def step(tool='read',arg='x',result='same',status='completed',error=None):
    return dict(tool=tool,argument=arg,status=status,artifact={'sha256':result} if status=='completed' else None,error=error)

def test_identical_and_alternating_and_three_part_loops_pause():
    a=step();b=step(arg='y');c=step(arg='z')
    assert u.loop_reason([a]*3)
    assert u.loop_reason([a,b]*3)
    assert u.loop_reason([a,b,c]*3)
    assert not u.loop_reason([a,b]*2)

def test_actual_progress_does_not_trigger_repetition_pause():
    assert not u.loop_reason([step(tool='append',result=str(i)) for i in range(9)])
    assert not u.loop_reason([step(arg=str(i)) for i in range(9)])

def test_consecutive_failures_without_artifacts_pause():
    assert u.loop_reason([step(arg=str(i),status='failed',error='failure') for i in range(4)])
    assert not u.loop_reason([step(status='failed'),step(result='new'),step(status='failed')])

def test_structured_argument_key_order_is_not_progress():
    assert u.loop_reason([step(arg=x) for x in ['{"a":1,"b":2}','{"b":2,"a":1}','{"a":1,"b":2}']])


def test_continue_carries_latest_authorized_human_instruction_without_erasing_progress():
    c=MagicMock();c.lock.return_value={'sequence':7};c.clock.return_value=100
    permission={'status':'succeeded','sequence':7,'actor':'owner','binding':'binding'}
    c.engine.begin.return_value.__enter__.return_value.execute.return_value.mappings.return_value.one.return_value=permission
    granted={'task_intent':'continue','semantic_target':'a'*32,'text':'Read the same saved page three times.'}
    saved={'terminal_stop_unknown':False,'billing':'reported','steps':[{'existing':True}],'total_tokens':123}
    c.open.side_effect=[granted,saved]
    a=PersonalTaskAgent(Mock(conversation=c));a.ready=Mock(return_value=True);a.guard=Mock();a.save=Mock()
    a.row=Mock(return_value={'id':'a'*32,'actor':'owner','binding':'binding','state':'stopped'})
    a.start('token','room','a'*32,'auth')
    assert saved['continuation_instruction']==granted['text'] and saved['steps']==[{'existing':True}]
    assert saved['resume_plan_sequence']==7
    assert saved['total_tokens']==123 and a.save.call_args.args[-1]=='ready'


def test_other_actor_continuation_cannot_supply_execution_instruction():
    import pytest
    from guduu_node_org.service import OrgError
    c=MagicMock();c.lock.return_value={'sequence':7}
    c.engine.begin.return_value.__enter__.return_value.execute.return_value.mappings.return_value.one.return_value={'status':'succeeded','sequence':7,'actor':'other','binding':'binding'}
    saved={'terminal_stop_unknown':False,'billing':'reported'}
    c.open.side_effect=[{'task_intent':'continue','semantic_target':'a'*32,'text':'different owner'},saved]
    a=PersonalTaskAgent(Mock(conversation=c));a.ready=Mock(return_value=True);a.guard=Mock();a.save=Mock();a.row=Mock(return_value={'actor':'owner','binding':'binding','state':'stopped'})
    with pytest.raises(OrgError):a.start('token','room','a'*32,'auth')
    a.save.assert_not_called();assert 'continuation_instruction' not in saved


def test_selection_checkpoint_usage_is_provisional_until_main_generation():
    from guduu_node_org import task_usage_observation as subject
    d={};subject.initialize(d)
    selection={'state':'uncertain','selection_pending':True,'billing':'reported','usage':dict(input_tokens=7,output_tokens=3,cached_input_tokens=0,total_tokens=10)}
    subject.record(d,'same',selection,phase='execution')
    subject.record(d,'same',selection,phase='execution')
    completed={'state':'succeeded','billing':'reported','usage':dict(input_tokens=27,output_tokens=13,cached_input_tokens=0,total_tokens=40)}
    subject.record(d,'same',completed,phase='execution')
    subject.record(d,'same',completed,phase='execution')
    view=subject.view(d)
    assert view['known_total_tokens']==40 and view['unknown_receipts']==0 and view['reported_receipts']==1
