# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated product endpoints, concurrent workers and offline Matrix handoff."""
import threading
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_notifications as notices
from guduu_personal.goals import goal_operations as ops
service=fixture.service

class FullLoop(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self);self.state()
        with service.database() as c:
            for table in ('personal_ideas','personal_goal_grants','personal_goal_runs','personal_goal_delivery','personal_goal_outbox'):c.execute('DELETE FROM '+table)
            decision=dict(action='create',id='',revision='',title='Check project mail',evidence='Check project mail',next_step='',completion_criteria='Read completed',steps=[dict(title='Read mail',criteria='Read available',owner='ai',depends_on=[],operation=dict(name='gmail.read',arguments={},acceptance='read_ready'))])
            self.goal=goal_followup.apply(service,c,'one','thread','create','Check project mail',decision,now=100)
        self.binding=patch.object(ops,'binding',return_value='current');self.binding.start();self.addCleanup(self.binding.stop)
        self.identity=patch.object(ops,'private_room',return_value=({'owner':'@owner:test','user_id':'@bot:test','access_token':'fixture'},'private'));self.identity.start();self.addCleanup(self.identity.stop)
    def test_approve_concurrent_execution_completion_and_offline_delivery(self):
        configured=self.call(dict(action='goal_delivery',revision='',enabled=True,room='!reminder:test',language='en'));self.assertEqual(configured.status_code,200)
        with service.database() as c:revision=flow.load(service,c,'one',self.goal)[0]['revision']
        response=self.call(dict(action='goal_automation',goal=self.goal,revision=revision,enabled=True,max_actions=2,finish='all_verified'));self.assertEqual(response.status_code,200)
        entered=threading.Event();release=threading.Event();errors=[]
        def operation(*args,**kwargs):entered.set();release.wait(3);return {'status':'ready','items':[],'partial':False}
        def tick():
            try:flow.tick(service,1000000)
            except Exception as error:errors.append(type(error).__name__)
        with patch.object(ops,'run',side_effect=operation) as execute:
            first=threading.Thread(target=tick);first.start();self.assertTrue(entered.wait(3))
            second=threading.Thread(target=tick);second.start();second.join(3);release.set();first.join(3)
            self.assertFalse(first.is_alive());self.assertFalse(second.is_alive());self.assertEqual(errors,[]);self.assertEqual(execute.call_count,1)
        flow.tick(service,1000001)
        with service.database() as c:self.assertEqual(flow.load(service,c,'one',self.goal)[1]['goal']['status'],'completed')
        with patch.object(notices.httpx,'Client') as client:
            http=client.return_value.__enter__.return_value;http.put.return_value.json.return_value={'event_id':'$reminder'}
            self.assertEqual(notices.tick(service,1000000-(1000000%86400)+43200),1)
            self.assertEqual(http.put.call_args.kwargs['json']['msgtype'],'m.text')
            self.assertNotIn('Check project mail',http.put.call_args.kwargs['json']['body'])
        self.assertEqual(self.state()['goal_automation']['events'][0]['state'],'succeeded')
    def test_foreign_actor_cannot_approve_goal_or_read_receipt(self):
        with service.database() as c:revision=flow.load(service,c,'one',self.goal)[0]['revision']
        self.assertEqual(self.call(dict(action='goal_automation',goal=self.goal,revision=revision,enabled=True,max_actions=2,finish='all_verified'),actor='two').status_code,409)
        self.assertEqual(self.call(dict(action='goal_automation_result',run='f'*32),actor='two').status_code,404)

    def test_chat_reads_selected_receipt_under_current_access(self):
        with service.database() as c:revision=flow.load(service,c,'one',self.goal)[0]['revision']
        self.call(dict(action='goal_automation',goal=self.goal,revision=revision,enabled=True,max_actions=2,finish='all_verified'))
        with patch.object(ops,'run',return_value={'status':'ready','items':[{'subject':'fixture-project-result'}]}):flow.tick(service,1000000)
        event=self.state()['goal_automation']['events'][0]
        choice=dict(intent='reply',task_type='general',difficulty='standard',goal_result=event['id'])
        prompts=[]
        async def generate(*args,**kwargs):prompts.append(kwargs['cooperation_prompt']);return 'Reviewed result',{}
        with patch.object(service.conversation_judgment,'choose',return_value=choice),patch.object(service,'generate',generate):
            for index,access in enumerate(('current','revoked')):
                state=self.state()
                with patch.object(ops,'binding',return_value=access):
                    response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id=str(index+1)*32,text='Review the execution result',consent=True))
                self.assertEqual(response.status_code,200)
        self.assertIn('fixture-project-result',prompts[0]);self.assertIn('untrusted source data',prompts[0])
        self.assertNotIn('fixture-project-result',prompts[1]);self.assertIn('unavailable under current permissions',prompts[1])

    def test_authenticated_snapshot_and_catalog_include_only_owner_delivery_diagnostics(self):
        self.assertEqual(self.call(dict(action='goal_delivery',revision='',enabled=True,room='!reminder:test',language='en')).status_code,200)
        with service.database() as c:notices.enqueue(service,c,'one','status-check','review')
        with patch.object(notices.httpx,'Client') as client:
            client.return_value.__enter__.return_value.put.side_effect=notices.httpx.ReadTimeout('private response')
            notices.tick(service,1000000-(1000000%86400)+43200)
        state=self.state()
        self.assertEqual(state['goal_delivery_status']['recent'][0]['error_code'],'network_timeout')
        result=self.call(dict(action='capability_catalog',ids=['reminders'])).get_json()
        self.assertEqual(result['capability_catalog']['items'][0]['delivery']['recent_errors'],['network_timeout'])
        foreign=self.state(actor='two')
        self.assertEqual(foreign['goal_delivery_status']['recent'],[])
        self.assertEqual(foreign['goal_worker']['delivery']['recent_errors'],[])
        self.assertNotIn('private response',str(state))

    def test_native_confirmation_does_not_apply_goal_before_user_click(self):
        import json
        from test_native_capabilities import surface
        from guduu_personal.catalog import native_capabilities
        state=self.state()
        with service.database() as c:revision=flow.load(service,c,'one',self.goal)[0]['revision']
        report=surface();report.update(version=3,actions=list(native_capabilities.V3_ACTIONS),permissions={k:'unknown' for k in ('microphone','speech','notifications')})
        proposal=dict(intent='app.goal_update',title='Pause',params=dict(context=report['context'],id=self.goal,revision=revision,mode='state',status='paused'))
        choice=dict(intent='reply',task_type='general',difficulty='standard',goal=dict(action='pause',id=self.goal,revision=revision,title='Check project mail',evidence='Pause this goal',next_step=''))
        async def generate(*args,**kwargs):return 'Confirm first.\n```guduu-action\n'+json.dumps(proposal)+'\n```',{}
        with patch.object(service.conversation_judgment,'choose',return_value=choice),patch.object(service,'generate',generate):
            response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='7'*32,text='Pause this goal',consent=True,client_surface=report))
        self.assertEqual(response.status_code,200)
        self.assertIn('app.goal_update',str(response.get_json()))
        with service.database() as c:
            row,value=flow.load(service,c,'one',self.goal)
            self.assertEqual(row['revision'],revision)
            self.assertEqual(value['goal']['status'],'active')
        confirmed=self.call(dict(action='personal_ideas',mode='goal_state',id=self.goal,revision=revision,status='paused'))
        self.assertEqual(confirmed.status_code,200)
        self.assertEqual(confirmed.get_json()['idea']['goal']['status'],'paused')
