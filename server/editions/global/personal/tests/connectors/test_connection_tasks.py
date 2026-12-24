# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from guduu_personal.goals import task_delivery
"""Durable Gmail task authorization, cancellation and deduplication contracts."""
import unittest
import json
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.connectors import connection_tasks as tasks
from guduu_personal.goals import goal_automation
from guduu_personal.goals import goal_followup
service=fixture.service

def delivery(text, ids=()):
    return text+'<guduu_task_delivery>'+json.dumps({'status':'delivered','evidence_ids':list(ids)})+'</guduu_task_delivery>'


class ConnectionTasks(unittest.TestCase):
    call=fixture.Sessions.call
    def setUp(self):
        fixture.Sessions.setUp(self)
        self.state=self.call().get_json();self.thread=self.state['thread'];self.turn='9'*32
        with service.database() as c:
            c.execute('DELETE FROM personal_ideas')
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one',self.turn,self.thread,'pending',1,service.seal('one',self.turn,{'text':'Check my new mail','model':'test'})))
        self.readable=False;self.binding='first'
        for p in [patch.object(tasks.google_connection,'projection',side_effect=lambda _:dict(status='connected',gmail_readable=self.readable,configured=True,youtube_readable=False,email='test@example.invalid',scopes=[])),patch.object(tasks.google_connection,'binding',side_effect=lambda _:self.binding)]:
            p.start();self.addCleanup(p.stop)
        async def summarize(*args, **kwargs):
            snapshot=args[0]['_connector_evidence']
            ids=[v['id'] for v in snapshot.get('items',[]) if v.get('id')]
            return delivery('Checked the returned sources within the requested scope.',ids[:1]), {}
        for p in [patch.object(service, 'generate', side_effect=summarize), patch.object(service, 'model_settings', return_value={})]:
            p.start();self.addCleanup(p.stop)
        self.ident=tasks.prepare(service,'one',self.thread,self.turn,'Check my new mail','gmail')
    def test_summary_commit_rechecks_permission_and_snapshot(self):
        self.readable = True
        result = {"status": "ready", "items": [{"id": "real"}]}
        with patch.object(tasks.google_connection, "gmail_read", return_value=result):
            source = self.run_task()
        answer, receipt = tasks.reply_outcome(service, "one", self.ident,
                                              delivery("Valid summary", ["real"]), source)
        for allowed, proof, completed in ((False, receipt, False),
                                          (True, dict(receipt, snapshot="stale"), False),
                                          (True, receipt, True)):
            self.readable = allowed
            with service.database() as c:
                tasks.commit_reply(service, c, "one", self.ident, answer, proof)
                _, saved = goal_automation.load(service, c, "one", self.ident)
                self.assertEqual(saved["goal"]["status"] == "completed", completed)

    def test_inbox_request_distinguishes_permissions_from_mail_reads(self):
        self.assertEqual(tasks.inbox_request('Read my new messages', {'read_services':['gmail']}), 'gmail')
        for text in ('不要檢查我的郵箱', '“檢查下我的郵箱”是什麼意思？', '檢查一下我的郵箱權限'):
            self.assertEqual(tasks.inbox_request(text, {'connection':'google_status'}), 'google_status')
        self.assertEqual(tasks.inbox_request('檢查下我的郵箱', {'connection':'google_status'}), 'gmail')

    def test_ambiguous_summary_receipt_blocks_goal_without_repeating_read(self):
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'real'}]}) as read:
            self.run_task()
            async def ambiguous(*args, **kwargs):
                return ('Finding.<guduu_task_delivery>{"status":"needs_input","status":"delivered",'
                        '"evidence_ids":["real"]}</guduu_task_delivery>'), {}
            with patch.object(service,'generate',side_effect=ambiguous) as generate:
                tasks.summarize(service,'one',self.ident)
                self.assertEqual(generate.call_count,1)
            self.assertEqual(read.call_count,1)
        with service.database() as c:
            _,record=goal_automation.load(service,c,'one',self.ident)
        goal=record['goal']
        self.assertEqual(goal['status'],'blocked')
        self.assertEqual(goal['connection_task']['state'],'summary_unconfirmed')
        self.assertFalse(goal['milestones'][2]['completed'])
        self.assertNotIn('completed_at',goal)

    def run_task(self):return tasks.execute(service,'one',self.ident,self.thread,self.turn)
    def test_wait_resume_and_duplicate_do_not_reread(self):
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'subject':'Hello'}],'partial':False}) as read:
            blocked=self.run_task();self.assertEqual(blocked['status'],'blocked');read.assert_not_called()
            self.readable=True
            done=self.run_task();self.assertEqual(done['state'],'awaiting_summary');self.assertFalse(done['steps'][2]['completed'])
            self.assertEqual(self.run_task()['result'],done['result']);self.assertEqual(read.call_count,1)
        self.assertEqual(tasks.prepare(service,'one',self.thread,self.turn,'Check my new mail','gmail'),self.ident)
    def connection_goals(self):
        with service.database() as c:
            return [v for _,v in goal_followup.rows(service,c,'one') if (v.get('goal') or {}).get('connection_task')]
    def test_repeated_check_reuses_the_finished_goal_for_the_same_service(self):
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'real'}],'partial':False}) as read:
            first=self.run_task();tasks.summarize(service,'one',self.ident)
            with service.database() as c:self.assertEqual(tasks.project(service,c,'one',self.ident)['status'],'completed')
            second='8'*32
            with service.database() as c:
                c.execute("UPDATE turns SET status='succeeded' WHERE id=?",(self.turn,))
                c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one',second,self.thread,'pending',1,service.seal('one',second,{'text':'Check my mail again','model':'test'})))
            again=tasks.prepare(service,'one',self.thread,second,'Check my mail again','gmail')
            self.assertEqual(again,self.ident);self.assertEqual(len(self.connection_goals()),1)
            goal=self.connection_goals()[0]['goal']
            self.assertEqual((goal['status'],goal['source_turn'],goal['connection_task']['state']),('active',second,'waiting_authorization'))
            self.assertFalse(any(step['completed'] for step in goal['milestones']))
            self.assertNotIn('result',goal['connection_task']);self.assertNotIn('summary',goal['connection_task'])
            # The earlier turn no longer drives the task; the new turn performs a fresh read.
            with self.assertRaises(service.Rejected):self.run_task()
            self.assertEqual(tasks.execute(service,'one',again,self.thread,second)['state'],'awaiting_summary')
            self.assertEqual(read.call_count,2)
            self.assertIsNotNone(first['result'])
    def test_in_flight_check_is_not_hijacked_by_a_new_turn(self):
        with service.database() as c:
            _,record=goal_automation.load(service,c,'one',self.ident)
            record['goal']['connection_task'].update(state='reading',started=__import__('time').time());goal_followup.save(service,c,'one',record)
        other=tasks.prepare(service,'one',self.thread,'7'*32,'Check my mail','gmail')
        self.assertNotEqual(other,self.ident);self.assertEqual(len(self.connection_goals()),2)
        with service.database() as c:
            self.assertEqual(goal_automation.load(service,c,'one',self.ident)[1]['goal']['connection_task']['source_turn'],self.turn)
    def test_paused_check_is_not_reused(self):
        with service.database() as c:
            _,record=goal_automation.load(service,c,'one',self.ident);record['goal']['status']='paused';goal_followup.save(service,c,'one',record)
        self.assertNotEqual(tasks.prepare(service,'one',self.thread,'6'*32,'Check my mail','gmail'),self.ident)
    def test_partial_remains_unfinished(self):
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[],'partial':True}):
            result=self.run_task()
        self.assertEqual(result['state'],'awaiting_summary');self.assertEqual(result['status'],'active');self.assertFalse(result['steps'][-1]['completed'])
    def test_disconnect_discards_result(self):
        self.readable=True
        def read(*_,**kwargs):self.binding='changed';return {'status':'ready','items':[{'subject':'private'}]}
        with patch.object(tasks.google_connection,'gmail_read',side_effect=read):result=self.run_task()
        self.assertEqual(result['state'],'recovery_required');self.assertEqual(result['status'],'blocked');self.assertIsNone(result['result'])
    def test_other_actor_cannot_run_task(self):
        with patch.object(tasks.google_connection,'gmail_read') as read,self.assertRaises(service.Rejected):
            tasks.execute(service,'two',self.ident,self.thread,self.turn)
        read.assert_not_called()
    def test_paused_task_is_not_resumed_by_callback(self):
        with service.database() as c:
            _,record=goal_automation.load(service,c,'one',self.ident);record['goal']['status']='paused';goal_followup.save(service,c,'one',record)
        with self.assertRaises(service.Rejected) as error:self.run_task()
        self.assertEqual(error.exception.code,'GOAL_PAUSED')
    def test_cancelled_source_discards_result(self):
        self.readable=True
        def read(*_,**kwargs):
            with service.database() as c:c.execute("UPDATE turns SET status='stopped' WHERE id=?",(self.turn,))
            return {'status':'ready','items':[{'subject':'private'}]}
        with patch.object(tasks.google_connection,'gmail_read',side_effect=read):result=self.run_task()
        self.assertEqual(result['state'],'failed');self.assertIsNone(result['result'])
    def test_callback_endpoint_is_bound_to_original_turn_and_actor(self):
        with service.database() as c:
            c.execute("UPDATE turns SET status='succeeded',document=? WHERE id=?",(service.seal('one',self.turn,{'text':'Check mail','model':'test','reply':'Authorize','connection_task_id':self.ident}),self.turn))
        with service.database() as c:revision=tasks.project(service,c,'one',self.ident)['revision']
        body=dict(action='goal_read_resume',goal_revision=revision,revision=self.state['revision'],thread=self.thread,source_turn=self.turn,goal=self.ident)
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[]}) as read:
            self.assertEqual(self.call({**body,'source_turn':'wrong'}).status_code,404)
            self.assertEqual(self.call({**body,'revision':'stale'}).status_code,409)
            self.assertEqual(self.call(body,actor='two').status_code,409)
            self.assertEqual(self.call(body).get_json()['connection_task']['state'],'completed')
            self.assertEqual(self.call(body).status_code,200)
            self.assertEqual(read.call_count,1)
    def test_cancelled_source_is_checked_before_provider_call(self):
        self.readable=True
        with service.database() as c:c.execute("UPDATE turns SET status='stopped' WHERE id=?",(self.turn,))
        with patch.object(tasks.google_connection,'gmail_read') as read,self.assertRaises(service.Rejected):self.run_task()
        read.assert_not_called()
    def test_three_newest_read_is_bounded_and_evidence_is_separate(self):
        self.readable=True
        text='Check my three newest Gmail messages.'
        turn='7'*32
        with service.database() as c:
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one',turn,self.thread,'pending',2,service.seal('one',turn,{'text':text,'model':'test'})))
        ident=tasks.prepare(service,'one',self.thread,turn,text,'gmail')
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'a','subject':'Fixture'}]}) as read:
            tasks.execute(service,'one',ident,self.thread,turn)
        read.assert_called_once_with(service,'one',limit=3,query='in:inbox')
        async def generate(settings,*args,**kwargs):
            self.assertNotIn('Fixture',kwargs['cooperation_prompt'])
            self.assertEqual(settings['_connector_evidence']['items'][0]['subject'],'Fixture')
            review = settings['_connector_receipt_review']
            async def render(messages):
                self.assertIn('Fixture', messages[-1]['content'])
                return '{"status":"delivered","evidence_ids":["a"]}'
            valid = delivery('One source inspected.', ['a'])
            self.assertEqual(await review(valid, None), valid)
            return await review(delivery('One source inspected.', ['invented']), render), {}
        with patch.object(service,'generate',side_effect=generate):
            tasks.summarize(service,'one',ident)
        with service.database() as c:
            self.assertEqual(tasks.project(service,c,'one',ident)['state'],'completed')

    def test_chat_creates_goal_before_reply_and_resume_does_not_replay_chat(self):
        state=self.call().get_json();body=dict(action='send',revision=state['revision'],thread=self.thread,id='8'*32,text='檢查下我的郵箱',consent=True)
        route=dict(intent='reply',task_type='general',difficulty='standard',connection='none',needs_planning=True)
        async def generate(*args,**kwargs):
            self.assertNotIn('No new goal or plan was saved',kwargs['cooperation_prompt'])
            with service.database() as c:
                row=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',('one','8'*32)).fetchone()
                doc=service.unseal('one','8'*32,row['document'])
                self.assertTrue(doc['connection_task_id'])
                self.assertEqual(tasks.project(service,c,'one',doc['connection_task_id'])['state'],'waiting_authorization')
            return 'Authorize using the task card',{}
        with patch.object(service.conversation_judgment,'choose',return_value=route),patch.object(service,'generate',side_effect=generate) as model,patch.object(service.goal_planning,'plan') as planner,patch.object(tasks.google_connection,'gmail_read') as read:
            response=self.call(body)
            self.assertEqual(response.status_code,200,response.get_json())
            turn=next(v for v in response.get_json()['turns'] if v['id']=='8'*32)
            self.assertEqual(turn['status'],'succeeded',turn)
            self.assertEqual(turn['connection_task']['state'],'waiting_authorization')
            self.assertEqual(turn['goal_receipt'],turn['connection_task']['goal'])
            self.call(body);self.assertEqual(model.call_count,1);planner.assert_not_called();read.assert_not_called()

    def test_explicit_failed_read_recovery_uses_goal_revision(self):
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'unavailable'}) as read:
            failed=self.run_task();self.run_task();self.assertEqual(read.call_count,1)
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[]}) as read:
            with self.assertRaises(service.Rejected):tasks.execute(service,'one',self.ident,self.thread,self.turn,expected_revision='stale')
            read.assert_not_called()
            result=tasks.execute(service,'one',self.ident,self.thread,self.turn,expected_revision=failed['revision'])
            self.assertEqual(result['state'],'awaiting_summary');self.assertEqual(read.call_count,1)

    def test_goal_index_never_exports_provider_result_or_binding(self):
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'subject':'private'}]}):self.run_task()
        response=self.call(dict(action='personal_ideas',mode='list',revision='')).get_json()
        goal=response['idea_board']['items'][0]['goal']
        self.assertNotIn('connection_task',goal)
        self.assertEqual(goal['status'],'active')
    def test_mail_summary_skips_unrelated_device_catalog_at_real_chat_boundary(self):
        state=self.call().get_json();self.readable=True
        request='Check my three newest Gmail messages.'
        route=dict(intent='task_execution',task_type='general',difficulty='standard',connection='gmail',needs_planning=True)
        async def generate(settings,history,text,thread,**kwargs):
            self.assertEqual(text,request)
            self.assertIn(task_delivery.SUMMARY_PHASE,kwargs['cooperation_prompt'])
            self.assertEqual(len(settings['_connector_evidence']['items']),3)
            self.assertIn('memories',kwargs);self.assertIn('rules',kwargs);self.assertIn('standing',kwargs)
            self.assertTrue(settings['_read_tools'])
            return delivery('Three approval notices inspected.',['a','b','c']),{}
        with patch.object(service.conversation_judgment,'choose',return_value=route),patch.object(service,'generate',side_effect=generate),patch.object(service.native_capabilities,'prompt',side_effect=AssertionError('unrelated device contract loaded')),patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':i,'subject':'Approval'} for i in ['a','b','c']]}) as read:
            response=self.call(dict(action='send',revision=state['revision'],thread=self.thread,id='6'*32,text=request,consent=True)).get_json()
            turn=next(v for v in response['turns'] if v['id']=='6'*32)
            self.assertEqual(turn['status'],'succeeded',turn)
            self.assertEqual(turn['connection_task']['state'],'completed')
            read.assert_called_once_with(service,'one',limit=3,query='in:inbox')

    def test_interrupted_initial_summary_offers_explicit_recovery_without_reread(self):
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'a','subject':'Approval'}]}):self.run_task()
        with service.database() as c:
            c.execute('UPDATE turns SET status=?, document=? WHERE actor=? AND id=?',('uncertain',service.seal('one',self.turn,{'text':'Check mail','model':'test','connection_task_id':self.ident}),'one',self.turn))
            result=tasks.project(service,c,'one',self.ident)
        self.assertEqual(result['state'],'summary_unconfirmed')
        body=dict(action='goal_summary_resume',revision=self.state['revision'],goal_revision=result['revision'],thread=self.thread,source_turn=self.turn,goal=self.ident)
        with patch.object(tasks.google_connection,'gmail_read') as read:
            response=self.call(body)
            self.assertEqual(response.status_code,200,response.get_json())
            self.assertEqual(response.get_json()['connection_task']['state'],'completed')
            read.assert_not_called()

    def test_reauthorized_fresh_read_summarizes_on_uncertain_source_once(self):
        self.readable = True
        with patch.object(tasks.google_connection, 'gmail_read', return_value={'status':'ready','items':[]}):
            self.run_task()
        self.binding = 'reauthorized'
        with service.database() as c:
            doc = service.seal('one', self.turn, {'text':'Check mail','connection_task_id':self.ident})
            c.execute('UPDATE turns SET status=?,document=? WHERE actor=? AND id=?', ('uncertain',doc,'one',self.turn))
            prior = tasks.project(service,c,'one',self.ident)
        body = dict(action='goal_read_resume', revision=self.state['revision'], goal_revision=prior['revision'],
                    thread=self.thread, source_turn=self.turn, goal=self.ident)
        with patch.object(tasks.google_connection, 'gmail_read', return_value={'status':'ready','items':[{'id':'fresh','subject':'New mail'}]}) as read:
            for _ in range(2):
                response = self.call(body)
                self.assertEqual(response.status_code, 200, response.get_json())
                result = response.get_json()['connection_task']
                self.assertEqual(result['state'], 'completed')
                self.assertEqual(result['result']['items'][0]['id'], 'fresh')
            read.assert_called_once()
            service.generate.assert_called_once()

    def test_connected_read_task_avoids_second_channel_dispatch(self):
        state=self.call().get_json();self.readable=True
        route=dict(intent='task_execution',task_type='general',difficulty='standard',connection='gmail',needs_planning=True)
        async def generate(*args,**kwargs):return delivery('No unread mail was found.'),{}
        from guduu_personal.goals import private_task_routing
        with patch.object(service.conversation_judgment,'choose',return_value=route),patch.object(service,'generate',side_effect=generate),patch.object(private_task_routing,'choose') as dispatch,patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[]}) as read:
            result=self.call(dict(action='send',revision=state['revision'],thread=self.thread,id='7'*32,text='Check mail',consent=True)).get_json()
            turn=next(v for v in result['turns'] if v['id']=='7'*32)
            self.assertEqual(turn['status'],'succeeded');self.assertEqual(turn['connection_task']['state'],'completed')
            self.assertEqual(read.call_count,1);dispatch.assert_not_called()

    def test_oauth_callback_can_resume_before_reply_finishes(self):
        with service.database() as c:
            c.execute("UPDATE turns SET document=? WHERE id=?",(service.seal('one',self.turn,{'text':'Check mail','model':'test','connection_task_id':self.ident}),self.turn))
            revision=tasks.project(service,c,'one',self.ident)['revision']
        self.readable=True
        body=dict(action='goal_read_resume',revision=self.state['revision'],goal_revision=revision,thread=self.thread,source_turn=self.turn,goal=self.ident)
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[]}) as read:
            response=self.call(body)
            self.assertEqual(response.status_code,200,response.get_json())
            self.assertEqual(response.get_json()['connection_task']['state'],'completed')
            self.assertEqual(self.call(body).status_code,200)
            self.assertEqual(read.call_count,1)

    def test_summary_failure_is_retained_without_model_replay(self):
        self.readable = True
        with patch.object(tasks.google_connection, 'gmail_read', return_value={'status':'ready','items':[]}):
            self.run_task()
        with patch.object(service, 'generate', side_effect=RuntimeError('unknown')) as generate:
            tasks.summarize(service, 'one', self.ident)
            tasks.summarize(service, 'one', self.ident)
        self.assertEqual(generate.call_count, 1)
        with service.database() as c:
            result = tasks.project(service, c, 'one', self.ident)
        self.assertEqual(result['state'], 'summary_unconfirmed')
        self.assertFalse(result['steps'][2]['completed'])

    def test_pause_during_summary_discards_delivery(self):
        self.readable = True
        with patch.object(tasks.google_connection, 'gmail_read', return_value={'status':'ready','items':[]}):
            self.run_task()
        async def generate(*args, **kwargs):
            with service.database() as c:
                _, record = goal_automation.load(service, c, 'one', self.ident)
                record['goal']['status'] = 'paused'
                goal_followup.save(service, c, 'one', record)
            return 'Do not deliver', {}
        with patch.object(service, 'generate', side_effect=generate):
            tasks.summarize(service, 'one', self.ident)
        with service.database() as c:
            result = tasks.project(service, c, 'one', self.ident)
        self.assertEqual(result['summary'], '')
        self.assertEqual(result['status'], 'paused')

    def test_summary_delivery_and_duplicate_callback(self):
        self.readable = True
        with patch.object(tasks.google_connection, 'gmail_read', return_value={'status':'ready','items':[]}):
            self.run_task()
        async def generate(*args, **kwargs):
            return delivery('No unread messages found in this check.'), {}
        with patch.object(service, 'generate', side_effect=generate) as generate:
            tasks.summarize(service, 'one', self.ident)
            tasks.summarize(service, 'one', self.ident)
        self.assertEqual(generate.call_count, 1)
        with service.database() as c:
            result = tasks.project(service, c, 'one', self.ident)
        self.assertEqual(result['state'], 'completed')
        self.assertIn('No unread', result['summary'])
        self.assertEqual(result['events'][-1]['state'], 'succeeded')

    def test_body_read_uses_only_current_task_ids_and_cached_evidence(self):
        from guduu_personal.connectors import connection_task_reads
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'abc','subject':'Review'}]}):self.run_task()
        reader=connection_task_reads.Reads(service,'one',self.ident)
        with patch.object(tasks.google_connection,'gmail_detail',return_value={'id':'abc','text':'Action required'}) as detail:
            with self.assertRaises(ValueError):reader.detail({'id':'def'})
            detail.assert_not_called()
            self.assertEqual(reader.detail({'id':'abc'})['text'],'Action required')
            reader.detail({'id':'abc'})
            self.assertEqual(detail.call_count,1)
            self.binding='revoked'
            with self.assertRaises(RuntimeError):reader.detail({'id':'abc'})
        with service.database() as c:
            result=tasks.project(service,c,'one',self.ident)
        self.assertIsNone(result['result'])
        self.assertEqual(result['summary'],'')
        self.assertEqual(result['events'][-1]['operation'],'detail')

    def test_body_read_discards_result_when_paused_during_fetch(self):
        from guduu_personal.connectors import connection_task_reads
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'abc'}]}):self.run_task()
        def detail(*args):
            with service.database() as c:
                _,record=goal_automation.load(service,c,'one',self.ident)
                record['goal']['status']='paused';goal_followup.save(service,c,'one',record)
            return {'id':'abc','text':'Must be discarded'}
        with patch.object(tasks.google_connection,'gmail_detail',side_effect=detail),self.assertRaises(RuntimeError):
            connection_task_reads.Reads(service,'one',self.ident).detail({'id':'abc'})
        with service.database() as c:
            _,record=goal_automation.load(service,c,'one',self.ident)
        self.assertNotIn('details',record['goal']['connection_task'])

    def test_goal_index_exports_facts_without_source_content(self):
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'subject':'private subject'}]}):self.run_task()
        response=self.call(dict(action='personal_ideas',mode='list',revision='')).get_json()
        events=response['idea_board']['items'][0]['goal']['execution_events']
        self.assertEqual(events[-1]['operation'],'read')
        self.assertEqual(events[-1]['count'],1)
        self.assertNotIn('private subject',str(response))
        self.assertNotIn('binding',str(response))

    def test_existing_read_connectors_share_delivery_lifecycle(self):
        for name in ('youtube','x','notion','dropbox','slack'):
            with self.subTest(service=name),patch.object(tasks.adapters,'state',return_value={'readable':True,'configured':True}),patch.object(tasks.adapters,'binding',return_value='binding'),patch.object(tasks.adapters,'read',return_value={'status':'ready','items':[{'id':'abc','title':'Source'}],'partial':True}) as read:
                ident=tasks.prepare(service,'one',self.thread,self.turn,'Inspect my '+name,name)
                result=tasks.execute(service,'one',ident,self.thread,self.turn)
                self.assertEqual(result['service'],name)
                self.assertEqual(result['state'],'awaiting_summary')
                read.assert_called_once_with(service,'one',name)
                tasks.summarize(service,'one',ident)
                with service.database() as c:result=tasks.project(service,c,'one',ident)
                self.assertEqual(result['state'],'completed')
                self.assertTrue(result['summary'])
                self.assertEqual(result['result']['connector'],name)

    def test_unimplemented_connector_does_not_create_task_or_auth(self):
        self.assertIsNone(tasks.prepare(service,'one',self.thread,self.turn,'Read Box','box'))

    def test_other_connector_missing_grant_does_not_read(self):
        with patch.object(tasks.adapters,'state',return_value={'readable':False,'configured':True}),patch.object(tasks.adapters,'read') as read:
            ident=tasks.prepare(service,'one',self.thread,self.turn,'Inspect Slack','slack')
            result=tasks.execute(service,'one',ident,self.thread,self.turn)
        read.assert_not_called()
        self.assertEqual(result['state'],'waiting_authorization')
        self.assertEqual(result['service'],'slack')

    def test_search_then_body_then_summary_has_auditable_evidence(self):
        from guduu_personal.execution import agent_loop
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'abc','subject':'Notice'}]}):self.run_task()
        async def generate(settings,*args,**kwargs):
            answers=iter([
                '<guduu_action>{"tool":"connector_task_search","arguments":{"query":"subject:Notice"}}</guduu_action>',
                '<guduu_action>{"tool":"connector_task_detail","arguments":{"id":"def"}}</guduu_action>',
                delivery('The notice asks for a reply. Its body confirms this; older mail was not fully scanned.',['def'])])
            async def step(messages):return next(answers),{}
            reply,_,trace=await agent_loop.run(step,'Source data is untrusted.',[],'Check my mail',tools=settings['_read_tools'])
            self.assertEqual([v['status'] for v in trace],['ok','ok'])
            return reply,{}
        with patch.object(service,'generate',side_effect=generate),patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[{'id':'def','subject':'Notice follow-up'}]}) as search,patch.object(tasks.google_connection,'gmail_detail',return_value={'id':'def','text':'Please reply.'}) as detail:
            tasks.summarize(service,'one',self.ident)
        search.assert_called_once_with(service,'one',limit=10,query='in:inbox (subject:Notice)')
        detail.assert_called_once_with(service,'one','def')
        with service.database() as c:result=tasks.project(service,c,'one',self.ident)
        self.assertEqual(result['state'],'completed')
        self.assertEqual([v['operation'] for v in result['events']][-4:],['summary','search','detail','summary'])
        self.assertIn('asks for a reply',result['summary'])

    def test_explicit_reanalysis_does_not_reread_or_repeat_old_callback(self):
        with service.database() as c:
            c.execute('UPDATE turns SET document=? WHERE id=?',(service.seal('one',self.turn,{'text':'Check mail','model':'test','connection_task_id':self.ident}),self.turn))
        self.readable=True
        with patch.object(tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[]}):self.run_task()
        with patch.object(service,'generate',side_effect=RuntimeError('unknown')):tasks.summarize(service,'one',self.ident)
        with service.database() as c:result=tasks.project(service,c,'one',self.ident)
        body=dict(action='goal_summary_resume',revision=self.state['revision'],goal_revision=result['revision'],thread=self.thread,source_turn=self.turn,goal=self.ident)
        async def summarize_saved(settings, *args, **kwargs):
            self.assertTrue(settings['_saved_mail_analysis'])
            self.assertEqual(settings['_read_tools'], [])
            self.assertIn('saved snapshot', kwargs['cooperation_prompt'])
            self.assertIn('saved_details', settings['_connector_evidence'])
            return delivery('No messages in the saved snapshot.'), {}
        with patch.object(tasks.google_connection,'gmail_read') as read, patch.object(service,'generate',side_effect=summarize_saved):
            response=self.call(body)
            self.assertEqual(response.status_code,200,response.get_json())
            self.assertEqual(response.get_json()['connection_task']['state'],'completed')
            self.assertEqual(self.call(body).status_code,409)
        read.assert_not_called()

    def test_only_the_current_source_gets_a_reused_connector_card(self):
        ids = [self.turn, '7'*32, '8'*32]
        with service.database() as c:
            for pos, ident in enumerate(ids):
                doc = dict(text='Check again', model='test', reply='Original reply',
                           connection_task_id=self.ident, connection_cards=[{'service': 'gmail'}])
                c.execute('INSERT OR REPLACE INTO turns VALUES(?,?,?,?,?,?)',
                          ('one', ident, self.thread, 'pending' if pos == 2 else 'succeeded',
                           service.time.time() - 3 + pos, service.seal('one', ident, doc)))
            _, record = goal_automation.load(service, c, 'one', self.ident)
            task = record['goal']['connection_task']
            task.update(source_turn=ids[-1], started=service.time.time())
            for name in tasks.adapters.SERVICES:
                with self.subTest(service=name):
                    task.update(service=name, state='reading')
                    goal_followup.save(service, c, 'one', record)
                    turns = service.snapshot(c, 'one')['turns']
                    self.assertEqual([v['id'] for v in turns if v['connection_task']], [ids[-1]])
                    self.assertEqual(turns[-1]['connection_task']['state'], 'reading')
                    self.assertFalse(any(v['connection_cards'] for v in turns[:-1]))
                    self.assertEqual([v['reply'] for v in turns[:-1]], ['Original reply'] * 2)
            c.execute("UPDATE turns SET status='succeeded' WHERE actor=? AND id=?", ('one', ids[-1]))
            task.update(service='gmail', state='waiting_authorization')
            goal_followup.save(service, c, 'one', record)
            turns = service.snapshot(c, 'one')['turns']
            self.assertEqual([v['id'] for v in turns if v['connection_cards']], [ids[-1]])
            task.update(service='gmail', state='completed', thread='different-thread', summary='Other chat')
            goal_followup.save(service, c, 'one', record)
            self.assertFalse(any(v['connection_task'] for v in service.snapshot(c, 'one')['turns']))

    def test_reuse_keeps_a_recovered_summary_on_its_original_turn(self):
        self.readable = True
        with service.database() as c:
            doc = dict(text='Check', model='test', reply='Original reply', connection_task_id=self.ident)
            c.execute("UPDATE turns SET status='succeeded',document=? WHERE actor=? AND id=?",
                      (service.seal('one', self.turn, doc), 'one', self.turn))
            _, record = goal_automation.load(service, c, 'one', self.ident)
            task = record['goal']['connection_task']
            task.update(state='completed', binding=self.binding, summary='Saved summary',
                        delivered_in_reply=False, result={'items':[{'id':'private'}]})
            goal_followup.save(service, c, 'one', record)
        self.assertEqual(tasks.prepare(service, 'one', self.thread, '8'*32, 'Check again', 'gmail'), self.ident)
        turn = self.call().get_json()['turns'][0]
        self.assertEqual(turn['reply'], 'Original reply')
        self.assertEqual(turn['connection_task']['summary'], 'Saved summary')
        self.assertNotIn('result', turn['connection_task'])
        self.assertNotIn('action', turn['connection_task'])
        self.binding = 'other'
        self.assertIsNone(self.call().get_json()['turns'][0]['connection_task'])
