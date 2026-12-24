# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Foreground turns defer background work without losing paid receipts."""
import json
from types import SimpleNamespace
from unittest.mock import Mock
from sqlalchemy import create_engine, insert
from guduu_node_org.channel_ai_agent import PersonalTaskAgent
from guduu_node_org.channel_ai_agent_schema import metadata, jobs
from guduu_node_org.service import OrgError


def setup():
    c=Mock();c.engine=create_engine('sqlite://');metadata.create_all(c.engine)
    c.tasks=SimpleNamespace(service=SimpleNamespace(namespace='test'),verifier=SimpleNamespace(server_name='test'))
    c.clock.return_value=100;c.lock.return_value={'sequence':9}
    c.where=lambda t,r,ch:(t.c.namespace=='test',t.c.server_name=='test',t.c.room_id==r,t.c.channel==ch)
    c.open=lambda row:json.loads(row['document']);c.seal=lambda row,data:json.dumps(data)
    d=dict(sequence=9,deadline=1000,window_tokens=0,total_tokens=0,token='token',event='$event',
           pending={'id':'a'*32,'prompt':'unchanged'},steps=[],loaded_skills=[],phase='act',remaining=[],notes='',reason='',billing='not_sent')
    with c.engine.begin() as conn:
        conn.execute(insert(jobs).values(namespace='test',server_name='test',room_id='room',channel='room',id='b'*32,
            actor='owner',binding='binding',state='ready',version='v',updated_at=100,document=json.dumps(d)))
    service=Mock(conversation=c);service.execution.control.return_value={'foreground_busy':False}
    agent=PersonalTaskAgent(service);agent.guard=Mock()
    return agent,c,d


def test_busy_before_dispatch_yields_and_idle_resumes_same_request():
    a,c,d=setup();a.service.execution.control.return_value={'foreground_busy':True}
    assert a.tick()=='foreground_wait'
    c.agent_generate.assert_not_called()
    with c.engine.connect() as conn:
        row=a.row(conn,'room');saved=c.open(row)
        assert row['state']=='ready' and saved['pending']==d['pending'] and saved['deadline']==1000
    a.service.execution.control.return_value={'foreground_busy':False}
    c.agent_generate.return_value={'state':'budget_paused','billing':'not_sent','budget':{'generation':'g','quote':{}}}
    assert a.tick()=='budget'
    assert c.agent_generate.call_args.args[4]=='a'*32


def test_chat_arrives_during_model_retains_receipt_for_readback():
    a,c,d=setup()
    receipt={'state':'succeeded','billing':'reported','usage':{'input_tokens':1,'output_tokens':1,'cached_input_tokens':0,'total_tokens':2},
             'text':json.dumps(dict(action='draft',title='test',content='saved model text',argument='',remaining=[],notes=''))}
    def model(*args):
        a.service.execution.control.return_value={'foreground_busy':True}
        return receipt
    c.agent_generate.side_effect=model
    assert a.tick()=='foreground_wait'
    with c.engine.connect() as conn:
        saved=c.open(a.row(conn,'room'))
        assert saved['pending']==d['pending'] and not saved['steps']
        assert saved['billing']=='reported'
    assert c.agent_generate.call_count==1
    # A subsequent busy tick must not even read the model receipt.
    assert a.tick()=='foreground_wait'
    assert c.agent_generate.call_count==1
    a.service.execution.control.return_value={'foreground_busy':False}
    c.agent_generate.side_effect=None;c.agent_generate.return_value=receipt
    assert a.tick()=='ready'
    assert c.agent_generate.call_args.args[4]=='a'*32
    with c.engine.connect() as conn:
        saved=c.open(a.row(conn,'room'))
        assert len(saved['steps'])==1 and saved['pending'] is None


def test_permission_failure_is_not_reclassified_as_chat_yield():
    a,c,d=setup();a.guard.side_effect=OrgError('FORBIDDEN',403)
    a.service.execution.control.return_value={'foreground_busy':True}
    assert a.tick()=='paused'
    c.agent_generate.assert_not_called()


def paused_auth(a,c,*,state='paused',cause='authentication',billing='reported'):
    from sqlalchemy import update
    with c.engine.begin() as conn:
        row=a.row(conn,'room');d=c.open(row)
        d.update(wait_cause=cause,failure_code='LOGIN_REQUIRED',billing=billing)
        conn.execute(update(jobs).values(state=state,document=json.dumps(d)))


def test_late_new_bearer_recovers_only_original_authentication_wait():
    a,c,d=setup();paused_auth(a,c)
    a.renew_credential('new-token','room','b'*32)
    with c.engine.connect() as conn:
        row=a.row(conn,'room');saved=c.open(row)
        assert row['state']=='ready' and saved['token']=='new-token'
        assert saved['deadline']==d['deadline'] and saved['pending']==d['pending']
        assert not saved.get('wait_cause')
    c.agent_generate.assert_not_called()
    a.guard.assert_called_once()


def test_same_stale_bearer_cannot_resume_authentication_wait():
    a,c,d=setup();paused_auth(a,c)
    a.renew_credential('token','room','b'*32)
    with c.engine.connect() as conn:assert a.row(conn,'room')['state']=='paused'
    a.guard.assert_not_called()


import pytest
@pytest.mark.parametrize('state,cause,billing',[
    ('stopped','authentication','reported'),('paused','input','reported'),
    ('uncertain','authentication','unknown'),('paused','authentication','unknown')])
def test_new_bearer_cannot_resume_stop_manual_pause_or_unknown(state,cause,billing):
    a,c,d=setup();paused_auth(a,c,state=state,cause=cause,billing=billing)
    a.renew_credential('new-token','room','b'*32)
    with c.engine.connect() as conn:assert a.row(conn,'room')['state']==state
    a.guard.assert_not_called()


def test_expired_grant_and_changed_authority_stay_paused():
    a,c,d=setup();paused_auth(a,c);c.clock.return_value=1001
    a.renew_credential('new-token','room','b'*32);a.guard.assert_not_called()
    c.clock.return_value=100;a.guard.side_effect=OrgError('TASK_CHANGED',409)
    with pytest.raises(OrgError):a.renew_credential('new-token','room','b'*32)
    with c.engine.connect() as conn:assert a.row(conn,'room')['state']=='paused'


def test_completed_tool_receipt_is_committed_before_next_tick_yields():
    a,c,d=setup()
    a.service.execution.control.side_effect=[{'foreground_busy':False},{'foreground_busy':False},{'foreground_busy':True}]
    c.agent_generate.return_value={'state':'succeeded','billing':'reported',
        'usage':{'input_tokens':1,'output_tokens':1,'cached_input_tokens':0,'total_tokens':2},
        'text':json.dumps(dict(action='calculate',title='sum',content='',argument='1+1',remaining=[],notes=''))}
    assert a.tick()=='ready'
    with c.engine.connect() as conn:
        saved=c.open(a.row(conn,'room'));assert len(saved['steps'])==1 and saved['pending'] is None
    assert a.tick()=='foreground_wait'
    assert c.agent_generate.call_count==1


def test_saved_selection_rechecks_are_bounded_and_keep_same_request():
    a,c,d=setup()
    c.agent_generate.return_value={'state':'uncertain','selection_pending':True,'billing':'reported',
        'usage':{'input_tokens':7,'output_tokens':3,'cached_input_tokens':0,'total_tokens':10},'text':'','model':''}
    for expected in ('ready','ready','waiting'):
        assert a.tick()==expected
        with c.engine.connect() as conn:
            row=a.row(conn,'room');saved=c.open(row)
            assert row['state']==expected and saved['pending']==d['pending'] and not saved['steps']
            from guduu_node_org import task_usage_observation
            assert task_usage_observation.view(saved)['known_total_tokens']==10
    assert a.tick()=='idle'
    assert c.agent_generate.call_count==3
