# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from unittest.mock import Mock
import pytest
from test_channel_ai_agent_stop import fixture
from guduu_node_org.service import OrgError

def setup():
 a,c,d=fixture(coding=False,state='budget');a.guard=Mock();c.clock.return_value=100
 c.lock.return_value={'sequence':9}
 d.update(sequence=9,billing='reported',pending={'id':'pending','prompt':'saved'},budget_quote={'generation':'g','quote':{'id':'q','revision':'qr'}})
 c.agent_budget.return_value={'confirmed':True,'quote':None,'generation':'g'}
 return a,c,d

def test_confirm_reuses_pending_without_model_and_duplicate_is_idempotent():
 a,c,d=setup();old=d['pending'].copy()
 a.budget('fresh','room','a'*32,'v','confirm','q','qr')
 assert d['pending']==old and d['token']=='fresh' and d['budget_quote'] is None
 assert a.save.call_args.args[-1]=='ready';c.agent_generate.assert_not_called()
 a.row.return_value['state']='ready';a.row.return_value['version']='new'
 a.budget('fresh','room','a'*32,'v','confirm','q','qr')
 assert c.agent_budget.call_count==1 and a.save.call_count==1

@pytest.mark.parametrize('change',['actor','binding','sequence','revision','quote','unknown','context'])
def test_changed_authority_budget_or_unknown_never_approves(change):
 a,c,d=setup();rev='v';qid='q'
 if change in ('actor','binding'):c.authority.snapshot.return_value['fingerprint' if change=='binding' else 'actor']='other'
 if change=='sequence':c.lock.return_value={'sequence':10}
 if change=='revision':rev='old'
 if change=='quote':qid='other'
 if change=='unknown':d['billing']='unknown'
 if change=='context':a.guard.side_effect=OrgError('TASK_CHANGED',409)
 with pytest.raises(OrgError):a.budget('fresh','room','a'*32,rev,'confirm',qid,'qr')
 c.agent_budget.assert_not_called();a.save.assert_not_called()

def test_refresh_cannot_resume_or_send_model():
 a,c,d=setup();c.agent_budget.return_value={'confirmed':False,'generation':'g','quote':{'id':'new','revision':'r'}}
 a.budget('fresh','room','a'*32,'v','refresh')
 assert a.save.call_args.args[-1]=='budget' and d['pending']['id']=='pending'
 c.agent_generate.assert_not_called()

def test_budget_read_hides_confirmation_from_other_owner():
 a,c,d=setup();assert a.view('token','room')['budget_quote']
 assert a.view('token','room')['can_continue'] is False
 c.authority.snapshot.return_value['actor']='other'
 assert a.view('token','room')['budget_quote'] is None


def test_cancelled_budget_task_can_explicitly_return_to_confirmation():
 a,c,d=setup();a.row.return_value['state']='stopped';d['terminal_stop_unknown']=False
 assert a.view('token','room')['can_continue'] is True
 assert a.view('token','room')['budget_quote'] is None
 c.agent_budget.assert_not_called();c.agent_generate.assert_not_called()


def test_worker_budget_checkpoint_survives_restart_without_resending():
 import json
 from sqlalchemy import create_engine,insert
 from types import SimpleNamespace
 from guduu_node_org.channel_ai_agent import PersonalTaskAgent
 from guduu_node_org.channel_ai_agent_schema import metadata,jobs
 c=Mock();c.engine=create_engine('sqlite://');metadata.create_all(c.engine)
 c.tasks=SimpleNamespace(service=SimpleNamespace(namespace='test'),verifier=SimpleNamespace(server_name='test'))
 c.clock.return_value=100;c.lock.return_value={'sequence':9}
 c.where=lambda t,r,ch:(t.c.namespace=='test',t.c.server_name=='test',t.c.room_id==r,t.c.channel==ch)
 c.open=lambda row:json.loads(row['document']);c.seal=lambda row,data:json.dumps(data)
 d=dict(sequence=9,deadline=1000,window_tokens=0,total_tokens=0,token='token',event='$event',
        pending={'id':'p'*32,'prompt':'unchanged'},steps=[{'title':'saved','artifact':{'content':'keep'}}],
        loaded_skills=[],phase='act',remaining=[],notes='',reason='',billing='not_sent')
 with c.engine.begin() as conn:
  conn.execute(insert(jobs).values(namespace='test',server_name='test',room_id='room',channel='room',id='a'*32,
       actor='owner',binding='binding',state='ready',version='v',updated_at=100,document=json.dumps(d)))
 c.agent_generate.return_value={'state':'budget_paused','billing':'reported','budget':{'generation':'g','quote':{'id':'q','revision':'r'}}}
 a=PersonalTaskAgent(Mock(conversation=c));a.guard=Mock()
 assert a.tick()=='budget'
 with c.engine.connect() as conn:
  row=a.row(conn,'room');saved=c.open(row)
  assert row['state']=='budget' and saved['pending']==d['pending'] and saved['steps']==d['steps']
 restarted=PersonalTaskAgent(Mock(conversation=c));restarted.guard=Mock()
 assert restarted.tick()=='idle';assert c.agent_generate.call_count==1
 c.agent_budget.assert_not_called()
