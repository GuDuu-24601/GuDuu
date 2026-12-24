# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real durable dialogue rows, synthetic model: no live inference or quota mutation."""
import copy,json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine,select,update
from guduu_node_org.channel_ai_conversation import ChannelAIConversation
from guduu_node_org.channel_ai_service import ChannelAIService
from guduu_node_org.channel_ai_natural import NaturalTasks
from guduu_node_org.channel_ai_schema import install_schema,turns,conversations
from guduu_node_org.service import OrgError

@pytest.fixture
def flow(monkeypatch):
 engine=create_engine('sqlite://');install_schema(engine)
 snap=dict(actor='owner',fingerprint='binding',personal=True,manager=True,members={'owner':{'name':'Owner','bindings':['join']}})
 tasks=SimpleNamespace(service=SimpleNamespace(engine=engine,namespace='test'),verifier=SimpleNamespace(server_name='test'),
  _scope=lambda t,r,ch:(t.c.namespace=='test',t.c.server_name=='test',t.c.room_id==r,t.c.channel==ch))
 auth=SimpleNamespace(tasks=tasks,snapshot=lambda *a,**k:copy.deepcopy(snap),audience=lambda s:{'owner':'join'},visible=lambda *a:True,
  verifier=SimpleNamespace(transport=lambda *a:{'events_before':[]}))
 c=ChannelAIConversation(auth,SimpleNamespace(options=lambda *a:[]),AESGCM(b'a'*32),clock=lambda:100)
 c.context=SimpleNamespace(effective=lambda *a:('ctx',{}),matches=lambda *a:True)
 execution=SimpleNamespace(context=lambda *a:None,read=lambda *a:None)
 service=ChannelAIService(c,execution);natural=NaturalTasks(service)
 event={'content':{'body':'Make a plan only'},'origin_server_ts':100000};states={}
 monkeypatch.setattr(NaturalTasks,'event',lambda *a:(copy.deepcopy(event),event['content']['body'],copy.deepcopy(states)))
 quote={'generation':'a'*32,'quote':{'id':'b'*32,'revision':'c'*32}}
 c.task_generate=Mock(return_value={'state':'budget_paused','budget':quote,'billing':'reported'})
 c.agent_budget=Mock(return_value={'generation':'a'*32,'confirmed':True,'quote':None})
 return natural,c,snap,event,states

def pause(flow):
 n,c,*_=flow;result=n.send('token','room','room','$event');turn=result['turns'][-1]
 assert turn['status']=='budget_paused' and turn['budget_quote'];return turn

def confirm(flow,turn):
 return flow[0].budget('token','room',turn['id'],turn['budget_revision'],'confirm','b'*32,'c'*32)

def test_explicit_confirm_reuses_original_request_once_and_keeps_plan_unstarted(flow):
 n,c,*_=flow;turn=pause(flow);original=c.task_generate.call_args
 assert n.send('token','room','room','$event')['turns'][-1]['status']=='budget_paused'
 assert c.task_generate.call_count==1;c.agent_budget.assert_not_called()
 plan=dict(goal='Goal',acceptance='Check',summary='Plan',steps=[dict(title='One',output='Document')],questions=[])
 c.task_generate.return_value={'state':'succeeded','text':json.dumps(dict(action='plan',target=None,reply='Proposed',plan=plan)),'billing':'reported','usage':None}
 result=confirm(flow,turn)
 assert result['turns'][-1]['status']=='succeeded' and result['execution'] is None
 assert c.task_generate.call_count==2 and c.task_generate.call_args==original
 confirm(flow,turn)
 assert c.task_generate.call_count==2 and c.agent_budget.call_count==1

@pytest.mark.parametrize('change',['actor','binding','membership','event','description','context','sequence','quote'])
def test_changed_binding_or_context_rejects_before_quota_approval(flow,change):
 n,c,snap,event,states=flow;turn=pause(flow)
 if change=='actor':snap['actor']='other'
 if change=='binding':snap['fingerprint']='new'
 if change=='membership':snap['members']['other']={'name':'Other','bindings':['new']}
 if change=='event':event['content']['body']='different'
 if change=='description':states[('co.guduu.personal.task','')]={'content':{'goal':'changed'}}
 if change=='context':c.context.effective=lambda *a:('changed',{})
 if change=='sequence':
  with c.engine.begin() as conn:conn.execute(update(conversations).values(sequence=99))
 if change=='quote':turn['budget_revision']='d'*32
 with pytest.raises(OrgError):confirm(flow,turn)
 c.agent_budget.assert_not_called();assert c.task_generate.call_count==1

def test_cancel_and_old_unknown_are_never_resumed(flow):
 n,c,*_=flow;turn=pause(flow)
 result=n.budget('token','room',turn['id'],turn['budget_revision'],'cancel')
 assert result['turns'][-1]['status']=='discarded' and result['turns'][-1]['budget_quote'] is None
 with pytest.raises(OrgError):confirm(flow,turn)
 with c.engine.begin() as conn:conn.execute(update(turns).values(status='uncertain'))
 with pytest.raises(OrgError):confirm(flow,turn)
 c.agent_budget.assert_not_called();assert c.task_generate.call_count==1

def test_refresh_changes_quote_not_request_or_inference(flow):
 n,c,*_=flow;turn=pause(flow)
 c.agent_budget.return_value={'generation':'a'*32,'confirmed':False,'quote':{'id':'d'*32,'revision':'e'*32}}
 refreshed=n.budget('token','room',turn['id'],turn['budget_revision'],'refresh')['turns'][-1]
 assert refreshed['budget_revision']!=turn['budget_revision'] and refreshed['budget_quote']['quote']['id']=='d'*32
 assert c.task_generate.call_count==1
 with pytest.raises(OrgError):confirm(flow,turn)
 assert c.agent_budget.call_count==1

def test_other_owner_cannot_see_quote(flow):
 n,c,snap,*_=flow;pause(flow);snap['actor']='other'
 assert n.service.read('other','room','room')['turns'][-1]['budget_quote'] is None

def test_changed_execution_binding_rejects_before_approval(flow):
 n,c,*_=flow;turn=pause(flow);original=n.service.read
 n.service.read=lambda *a,**k:dict(original(*a,**k),execution={'turn_id':'new','state':'stopped','task_revision':'changed'})
 with pytest.raises(OrgError):confirm(flow,turn)
 c.agent_budget.assert_not_called();assert c.task_generate.call_count==1

def test_paid_approval_lost_response_repeats_only_idempotent_approval_not_inference(flow):
 n,c,*_=flow;turn=pause(flow)
 c.agent_budget.side_effect=[TimeoutError(),{'generation':'a'*32,'confirmed':True,'quote':None}]
 with pytest.raises(TimeoutError):confirm(flow,turn)
 assert c.task_generate.call_count==1
 c.task_generate.return_value={'state':'uncertain','billing':'unknown','text':''}
 assert confirm(flow,turn)['turns'][-1]['status']=='uncertain'
 assert c.task_generate.call_count==2
 # Known same approval after the lost result is read-only, including unknown inference.
 confirm(flow,turn);assert c.task_generate.call_count==2

def test_second_budget_quote_needs_its_own_confirmation_and_process_remains_valid(flow):
 n,c,*_=flow;turn=pause(flow)
 c.task_generate.return_value={'state':'budget_paused','billing':'reported','budget':{'generation':'a'*32,'quote':{'id':'d'*32,'revision':'e'*32}}}
 second=confirm(flow,turn)['turns'][-1]
 assert second['status']=='budget_paused' and c.task_generate.call_count==2
 assert len({s['phase'] for s in second['process']})==len(second['process'])
 confirm(flow,turn);assert c.task_generate.call_count==2
 c.task_generate.return_value={'state':'succeeded','text':json.dumps(dict(action='reply',target=None,reply='Ready to discuss',plan=None)),'billing':'reported'}
 result=n.budget('token','room',second['id'],second['budget_revision'],'confirm','d'*32,'e'*32)
 assert result['turns'][-1]['status']=='succeeded' and c.task_generate.call_count==3


@pytest.mark.parametrize('age,expected',[(90,'running'),(150,'running'),(329,'running'),(330,'uncertain'),(331,'uncertain')])
def test_natural_plan_read_deadline_is_projection_only(flow,age,expected):
 n,c,*_=flow;pause(flow)
 with c.engine.begin() as conn:conn.execute(update(turns).values(status='running',created_at=1))
 c.clock=lambda:1+age
 assert n.service.read('token','room','room')['turns'][-1]['status']==expected
 with c.engine.connect() as conn:
  row=conn.execute(select(turns)).mappings().one()
  assert row['status']=='running' and 'budget_resume_at' not in c.open(row)

@pytest.mark.parametrize('status',['succeeded','uncertain','stopped','discarded','budget_paused'])
def test_terminal_or_paused_states_are_immediate(flow,status):
 n,c,*_=flow;pause(flow)
 with c.engine.begin() as conn:conn.execute(update(turns).values(status=status))
 c.clock=lambda:101
 assert n.service.read('token','room','room')['turns'][-1]['status']==status
 c.clock=lambda:10000
 assert n.service.read('token','room','room')['turns'][-1]['status']==status

def test_only_valid_confirmation_sets_resume_time_and_duplicates_never_extend(flow,monkeypatch):
 n,c,*_=flow;turn=pause(flow)
 c.agent_budget.return_value={'generation':'a'*32,'confirmed':False,'quote':None}
 turn=n.budget('token','room',turn['id'],turn['budget_revision'],'refresh')['turns'][-1]
 def stored():
  with c.engine.connect() as conn:return c.open(conn.execute(select(turns)).mappings().one())
 assert 'budget_resume_at' not in stored()
 c.agent_budget.return_value={'generation':'a'*32,'confirmed':True,'quote':None}
 monkeypatch.setattr(NaturalTasks,'complete',lambda self,*args:self.service.read('token','room','room'))
 c.clock=lambda:1000
 assert confirm(flow,turn)['turns'][-1]['status']=='running'
 assert stored()['budget_resume_at']==1000
 c.clock=lambda:1329
 assert confirm(flow,turn)['turns'][-1]['status']=='running'
 c.clock=lambda:1330
 assert confirm(flow,turn)['turns'][-1]['status']=='uncertain'
 assert stored()['budget_resume_at']==1000 and c.task_generate.call_count==1
 with pytest.raises(OrgError):n.budget('token','room',turn['id'],turn['budget_revision'],'refresh')
 assert stored()['budget_resume_at']==1000


def test_saved_result_checkpoint_recovers_exact_prompt_without_replanning(flow):
 n,c,*_=flow
 c.task_generate.return_value={'state':'uncertain','text':'','billing':'reported','authorization_pending':True}
 first=n.send('token','room','room','$event');original=c.task_generate.call_args
 assert first['turns'][-1]['status']=='uncertain'
 c.task_generate.return_value={'state':'succeeded','text':json.dumps(dict(action='reply',target=None,reply='Recovered',plan=None)),'billing':'reported'}
 recovered=n.send('fresh-token','room','room','$event')
 assert recovered['turns'][-1]['status']=='succeeded'
 assert c.task_generate.call_args.args[1:]==original.args[1:]
 assert c.task_generate.call_args.kwargs=={'cached_only':True}
 n.send('fresh-token','room','room','$event')
 assert c.task_generate.call_count==2


def test_recovery_endpoint_cannot_create_a_new_task(flow):
 n,c,*_=flow
 with pytest.raises(OrgError) as error:n.send('token','room','room','$event',cached_only=True)
 assert error.value.code=='TASK_RESULT_UNAVAILABLE'
 c.task_generate.assert_not_called()
