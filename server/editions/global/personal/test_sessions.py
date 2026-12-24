# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated service contract checks; no credentials, network or model calls."""
import asyncio, importlib.util, json, os, sys, tempfile, threading, types, unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(tempfile.mkdtemp(prefix='guduu-personal-test-'))
(ROOT/'key').write_bytes(os.urandom(32))
os.environ.update(PERSONAL_AI_DATA=str(ROOT),PERSONAL_AI_ORIGIN='https://test.invalid',PERSONAL_AI_MATRIX='http://test.invalid',PERSONAL_AI_SERVER='test.invalid')
sys.modules['runtime']=types.SimpleNamespace(generate=None)
spec=importlib.util.spec_from_file_location('personal_service',Path(__file__).with_name('app.py'))
service=importlib.util.module_from_spec(spec);sys.modules[spec.name]=service;spec.loader.exec_module(service)
service.PLATFORM_PATH=ROOT/'platform.json';service.PLATFORM_PATH.write_text('{}')

class Sessions(unittest.TestCase):
    def setUp(self):
        with service.database() as c:
            for table in ('accounts','turns','conversations'):c.execute('DROP TABLE IF EXISTS '+table)
        service.install()
        self.auth=patch.object(service,'identify',lambda:service.request.headers.get('Test-Actor','one'));self.auth.start();self.addCleanup(self.auth.stop)
        self.config=patch.object(service,'platform_settings',lambda *_:{'endpoint':'unused','key':'test','model':'test'});self.config.start();self.addCleanup(self.config.stop)
        self.model=patch.object(service,'model_settings',lambda *args,**kwargs:{'endpoint':'unused','key':'test','model':'test'});self.model.start();self.addCleanup(self.model.stop)
        self.judgment=patch.object(service.conversation_judgment,'choose',lambda *args,**kwargs:service.conversation_judgment.fallback());self.judgment.start();self.addCleanup(self.judgment.stop)
    def call(self,body=None,actor='one'):
        with service.app.test_client() as client:
            headers={'Origin':'https://test.invalid','Test-Actor':actor}
            return client.post('/personal-ai/api/v1/chat',json=body,headers=headers) if body else client.get('/personal-ai/api/v1/chat',headers=headers)
    def state(self,actor='one'):return self.call(actor=actor).get_json()
    def post(self,action,state,**kw):return self.call(dict(action=action,revision=state['revision'],**kw))
    def start(self,state):
        entered=threading.Event();release=threading.Event();result=[]
        async def generate(*args,**kwargs):
            entered.set()
            while not release.is_set():await asyncio.sleep(.01)
            return 'reply',{}
        mock=patch.object(service,'generate',generate);mock.start();self.addCleanup(mock.stop)
        body=dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='test',consent=True)
        thread=threading.Thread(target=lambda:result.append(self.call(body)));thread.start()
        self.addCleanup(lambda:(release.set(),thread.join(10)))
        self.assertTrue(entered.wait(10), "Fixture worker did not enter the model stub")
        return release,thread,result,body
    def test_private_compose_returns_local_draft_without_gmail_dispatch(self):
        state = self.state()
        reply = 'Review <guduu_email_draft>{"to":"recipient_1","subject":"QA","body":"Amber"}</guduu_email_draft>'
        with patch.object(service.privacy_tasks, 'enabled', return_value=True), patch.object(
                service.main_chat_send, 'answer', return_value=(reply, {})), patch.object(
                service.gmail_outbox, 'dispatch') as dispatch:
            result = self.post('send', state, thread=state['thread'], id='b'*32,
                               text='Draft to qa@example.invalid', consent=True, send_scope='private_context')
        self.assertEqual(result.status_code, 200, result.get_json())
        turn = result.get_json()['turns'][0]
        self.assertEqual((turn['status'], turn['reply']), ('succeeded', 'Review'))
        draft = turn['email_draft']
        self.assertEqual((draft['state'], draft['to'], draft['body']), ('draft', 'qa@example.invalid', 'Amber'))
        dispatch.assert_not_called()

    def test_current_conversation_send_finalizes_original_without_managed_context(self):
        state=self.state()
        with patch.object(service.privacy_tasks,'enabled',return_value=True), patch.object(
                service.main_chat_send,'answer',return_value=('synthetic answer',{})) as answer:
            result=self.post('send',state,thread=state['thread'],id='b'*32,text='hello',consent=True,send_scope='current_conversation')
        self.assertEqual(result.status_code,200,result.get_json())
        turn=result.get_json()['turns'][0]
        self.assertEqual((turn['status'],turn['reply'],turn['memory_refs']),('succeeded','synthetic answer',[]))
        self.assertEqual(answer.call_args.args[1][-1],{'role':'user','content':'hello'})

    def test_context_budget_required_finalizes_turn_with_notice(self):
        state=self.state()
        async def generate(*args,**kwargs):
            raise service.model_access.UsageError('TASK_CONTEXT_BUDGET_REQUIRED')
        with patch.object(service,'generate',generate):
            result=self.post('send',state,thread=state['thread'],id='b'*32,text='hello',consent=True)
        self.assertEqual(result.status_code,200,result.get_json())
        turn=result.get_json()['turns'][0]
        self.assertEqual(turn['status'],'succeeded')
        self.assertIn('原任務預算不足',turn['reply'])
        self.assertEqual(self.state()['turns'][0]['status'],'succeeded')

    def test_idempotent_retry_compares_normalized_text_and_requested_files(self):
        state=self.state()
        async def generate(*args,**kwargs):return 'reply',{}
        with patch.object(service,'generate',generate):
            first=self.post('send',state,thread=state['thread'],id='b'*32,text='  hello  ',consent=True)
            self.assertEqual(first.status_code,200,first.get_json())
            repeated=self.post('send',state,thread=state['thread'],id='b'*32,text='  hello  ',consent=True)
            self.assertEqual(repeated.status_code,200,repeated.get_json())
            self.assertEqual(len(repeated.get_json()['turns']),1)
            changed=self.post('send',state,thread=state['thread'],id='b'*32,text='goodbye',consent=True)
            self.assertEqual((changed.status_code,changed.get_json()['error']),(409,'REQUEST_CONFLICT'))
        # A file attached automatically (named revision source) is not part of the request.
        with service.database() as c:
            row=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',('one','b'*32)).fetchone()
            doc=service.unseal('one','b'*32,row[0])
            self.assertEqual(doc['requested_attachments'],[])
            doc['attachments']=[{'id':'f'*32,'name':'report.docx'}]
            c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(service.seal('one','b'*32,doc),'one','b'*32))
        retried=self.post('send',state,thread=state['thread'],id='b'*32,text='hello',consent=True)
        self.assertEqual(retried.status_code,200,retried.get_json())
        other=self.post('send',state,thread=state['thread'],id='b'*32,text='hello',consent=True,attachments=['e'*32])
        self.assertEqual((other.status_code,other.get_json()['error']),(409,'REQUEST_CONFLICT'))


    def test_reservation_denial_projects_only_bounded_detail(self):
        state=self.state()
        doc={'text':'hello','model':'fixture','provider':'platform','failure_notice':'model_reservation_denied','failure_detail':{'code':'WEEKLY_BUDGET_EXCEEDED',
             'required_tokens':80281,'remaining_units':51688,'unit':'tokens','private':'never shown'}}
        other={'text':'hi','model':'fixture','provider':'platform','failure_notice':'unconfirmed','failure_detail':{'code':'X','required_tokens':1}}
        with service.database() as c:
            c.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)',('one','c'*32,state['thread'],'stopped',service.time.time(),service.seal('one','c'*32,doc)))
            c.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)',('one','d'*32,state['thread'],'stopped',service.time.time()+1,service.seal('one','d'*32,other)))
        snapshot=self.post('select',state,thread=state['thread']).get_json()
        turns={t['id']:t for t in snapshot['turns']}
        self.assertEqual(turns['c'*32]['failure_notice'],'model_reservation_denied')
        self.assertEqual(turns['c'*32]['failure_detail'],{'code':'WEEKLY_BUDGET_EXCEEDED','required_tokens':80281,'remaining_units':51688,'unit':'tokens'})
        self.assertEqual(turns['d'*32]['failure_detail'],{})

    def test_model_reaction_is_persisted_before_reply_and_survives_history(self):
        def choose(*args, **kwargs):
            kwargs['observe_reaction']('👍')
            return service.conversation_judgment.fallback()
        first=self.state()
        with patch.object(service.conversation_judgment,'choose',choose):
            release,worker,result,body=self.start(first)
            self.assertEqual(self.state()['turns'][0]['message_reaction'],{'emoji':'👍','source':'model'})
            second=self.post('restart',first).get_json()
            release.set();worker.join(10)
            restored=self.post('select',second,thread=first['thread']).get_json()
        self.assertEqual(restored['turns'][0]['message_reaction'],{'emoji':'👍','source':'model'})
        self.assertEqual(restored['turns'][0]['reply'],'reply')

    def test_no_decision_never_infers_reaction_from_pending_or_reply(self):
        first=self.state();release,worker,result,body=self.start(first)
        self.assertIsNone(self.state()['turns'][0]['message_reaction'])
        release.set();worker.join(10)
        self.assertEqual(self.state()['turns'][0]['reply'],'reply')
        self.assertIsNone(self.state()['turns'][0]['message_reaction'])

    def test_switch_during_reply_preserves_original(self):
        first=self.state();release,worker,result,body=self.start(first)
        second=self.post('restart',first).get_json();self.assertNotEqual(first['thread'],second['thread'])
        release.set();worker.join(10)
        self.assertEqual(result[0].get_json()['thread'],second['thread']);self.assertEqual(result[0].get_json()['turns'],[])
        restored=self.post('select',second,thread=first['thread']).get_json()
        self.assertEqual(restored['turns'][0]['reply'],'reply')
    def test_stop_wins_late_completion_and_dedup(self):
        first=self.state();release,worker,result,body=self.start(first)
        stopped=self.post('stop',first,thread=first['thread'],id='a'*32).get_json()
        self.assertEqual(stopped['turns'][0]['status'],'stopped');self.assertTrue(service.run_cancelled('one','a'*32))
        release.set();worker.join(10)
        self.assertIsNone(self.state()['turns'][0]['reply']);self.assertEqual(self.call(body).get_json()['turns'][0]['status'],'stopped')
        self.assertEqual(self.state()['remaining'],49)
    def test_actor_cannot_select_or_stop_other_actor(self):
        first=self.state();other=self.state('two')
        self.assertNotEqual(first['thread'],other['thread'])
        result=self.call(dict(action='select',revision=other['revision'],thread=first['thread']),actor='two');self.assertEqual(result.status_code,404)
        result=self.call(dict(action='stop',revision=other['revision'],thread=first['thread'],id='a'*32),actor='two');self.assertEqual(result.status_code,404)
        self.assertEqual(len(self.state('two')['threads']),1)
    def test_disabled_custom_source_cannot_change_or_export_history(self):
        first=self.state()
        rejected=self.post('settings',first,enabled=True,source='custom',provider='openai',model='test',key='secret')
        self.assertEqual(rejected.status_code,400)
        current=self.state()
        self.assertEqual(current['thread'],first['thread'])
        self.assertEqual(current['revision'],first['revision'])
        self.assertEqual(current['settings']['source'],'platform')
        self.assertFalse(current['has_key'])

    def test_fresh_followup_dispatches_once_and_get_never_replays(self):
        from guduu_personal.goals import private_task_routing; from guduu_personal.channel import private_task_bridge
        state=self.state()
        route=dict(id='c'*32,kind='existing',room='!task:test',name='Task',reason='Continue the task',text='Continue only',state='proposed',followup=True)
        body=dict(action='send',revision=state['revision'],thread=state['thread'],id='d'*32,text='Continue only',consent=True)
        def handoff(app,actor,body):
            self.assertEqual(body['turn'],'d'*32)
            with app.database() as c:return app.snapshot(c,actor)
        with patch.object(service.conversation_judgment,'choose',return_value=dict(intent='task_execution',task_type='general',difficulty='standard')), patch.object(private_task_routing,'choose',return_value=route), patch.object(private_task_bridge,'handoff',side_effect=handoff) as dispatch:
            self.assertEqual(self.call(body).status_code,200)
            self.assertEqual(dispatch.call_count,1)
            self.assertEqual(self.call(body).status_code,200)
            self.state()
            self.assertEqual(dispatch.call_count,1)

    def test_unknown_followup_is_persisted_without_automatic_resend(self):
        from guduu_personal.goals import private_task_routing; from guduu_personal.channel import private_task_bridge
        state=self.state()
        route=dict(id='c'*32,kind='existing',room='!task:test',name='Task',reason='Continue the task',text='Continue only',state='proposed',followup=True)
        body=dict(action='send',revision=state['revision'],thread=state['thread'],id='e'*32,text='Continue only',consent=True)
        with patch.object(service.conversation_judgment,'choose',return_value=dict(intent='task_execution',task_type='general',difficulty='standard')), patch.object(private_task_routing,'choose',return_value=route), patch.object(private_task_bridge,'handoff',side_effect=service.Rejected('TASK_HANDOFF_UNKNOWN',503)) as dispatch:
            response=self.call(body)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.get_json()['turns'][-1]['task_phase'],'unconfirmed')
            self.state();self.call(body)
            self.assertEqual(dispatch.call_count,1)

    def test_install_preserves_encrypted_history(self):
        first=self.state();release,worker,result,body=self.start(first);release.set();worker.join(10)
        with service.database() as c:
            before=c.execute('SELECT document FROM turns').fetchone()[0];c.execute('DROP TABLE conversations')
        service.install();service.install()
        after=self.state();self.assertEqual(after['turns'][0]['reply'],'reply');self.assertEqual(len(after['threads']),1)
        with service.database() as c:self.assertEqual(before,c.execute('SELECT document FROM turns').fetchone()[0])
    def test_origin_and_org_payload_rejected(self):
        first=self.state()
        result=self.post('restart',first,organization='forbidden');self.assertEqual(result.status_code,400)
        with service.app.test_client() as client:
            self.assertEqual(client.post('/personal-ai/api/v1/chat',json={'action':'restart','revision':first['revision']},headers={'Origin':'https://other.invalid'}).status_code,403)

    def test_memory_owner_scope_and_revision(self):
        first=self.state();other=self.state('two');identifier='b'*32
        saved=self.post('memory_save',first,id=identifier,content='Only account one knows cobalt-57',enabled=True)
        self.assertEqual(saved.status_code,200);state=saved.get_json()
        self.assertEqual(state['memories'][0]['source'],'manual')
        self.assertEqual(self.state('two')['memories'],[])
        denied=self.call(dict(action='memory_delete',revision=other['revision'],id=identifier),actor='two')
        self.assertEqual(denied.status_code,404)
        self.assertEqual(self.post('memory_toggle',first,id=identifier,enabled=False).status_code,409)
        with service.database() as c:
            raw=c.execute('SELECT document FROM accounts WHERE actor=?',('one',)).fetchone()[0]
            self.assertNotIn('cobalt-57',raw)

    def test_memory_disable_excludes_old_context_and_keeps_visible_history(self):
        state=self.post('memory_save',self.state(),id='b'*32,content='My test code is cobalt-57',enabled=True).get_json()
        received=[]
        async def generate(settings,history,text,thread,**kwargs):
            received.append((history,kwargs['memories']))
            return 'cobalt-57 [memory:'+'b'*32+']',{}
        with patch.object(service,'generate',generate):
            first=self.post('send',state,id='c'*32,thread=state['thread'],text='What is my code?',consent=True).get_json()
            self.assertEqual(len(received[0][1]),1)
            disabled=self.post('memory_toggle',first,id='b'*32,enabled=False).get_json()
            second=self.post('send',disabled,id='d'*32,thread=disabled['thread'],text='What do you remember?',consent=True).get_json()
        self.assertEqual(received[1],([],[]))
        self.assertEqual(len(second['turns']),2)
        deleted=self.post('memory_delete',second,id='b'*32).get_json()
        self.assertEqual(deleted['memories'],[])
        self.assertEqual(deleted['turns'][0]['reply'],first['turns'][0]['reply'])
        self.assertEqual(deleted['turns'][0]['memory_refs'],[{'id':'b'*32,'version':1}])

    def test_memory_change_discards_late_reply(self):
        state=self.post('memory_save',self.state(),id='b'*32,content='Preference',enabled=True).get_json()
        release,worker,result,body=self.start(state)
        changed=self.post('memory_delete',state,id='b'*32)
        self.assertEqual(changed.status_code,200)
        release.set();worker.join(10)
        final=self.state()
        self.assertEqual(final['turns'][0]['status'],'discarded')
        self.assertIsNone(final['turns'][0]['reply'])

    def test_expired_request_preserves_reply_for_fresh_owner_read_only(self):
        first=self.state();release,worker,result,body=self.start(first)
        def expired():raise service.Rejected('LOGIN_REQUIRED',401)
        with patch.object(service,'identify',expired):
            release.set();worker.join(10)
            # Saved but not returned: the client reads it back after renewing its sign-in.
            self.assertEqual(result[0].status_code,503)
            self.assertEqual(result[0].get_json()['error'],'RESULT_READ_REQUIRED')
            self.assertNotIn('reply',result[0].get_json())
            self.assertEqual(self.call().status_code,401)
        self.assertEqual(self.state('two')['turns'],[])
        with patch.object(service,'generate',side_effect=AssertionError('must not call model again')):
            restored=self.state()
            self.assertEqual(restored['turns'][0]['status'],'succeeded')
            self.assertEqual(restored['turns'][0]['reply'],'reply')
            repeated=self.call(body).get_json()
            self.assertEqual(repeated['turns'][0]['reply'],'reply')
            self.assertEqual(len(repeated['turns']),1)

    def test_identity_change_cannot_receive_in_flight_reply(self):
        first=self.state();release,worker,result,body=self.start(first)
        with patch.object(service,'identify',lambda:'two'):
            release.set();worker.join(10)
            self.assertEqual(result[0].status_code,401)
            self.assertNotIn('reply',result[0].get_json())
            self.assertEqual(self.state()['turns'],[])
        self.assertEqual(self.state()['turns'][0]['reply'],'reply')

    def test_memory_commands_do_not_call_model_and_are_actor_scoped(self):
        state=self.state()
        with patch.object(service,'generate',side_effect=AssertionError('must not call model')):
            saved=self.post('send',state,id='a'*32,thread=state['thread'],text='記住：我喜歡青茶',consent=True).get_json()
            self.assertEqual(saved['remaining'],50)
            self.assertEqual(saved['memories'][0]['content'],'我喜歡青茶')
            self.assertEqual(self.state('two')['memories'],[])
            forgotten=self.post('send',saved,id='c'*32,thread=state['thread'],text='忘記：我喜歡青茶',consent=True).get_json()
            self.assertEqual(forgotten['memories'],[])
            self.assertEqual(len(forgotten['turns']),2)

    def test_chat_memory_is_automatically_saved_and_actor_isolated(self):
        state=self.state()
        async def generate(*args,**kwargs):
            return 'Noted.<guduu_memory_suggestions>["I prefer concise replies"]</guduu_memory_suggestions>',{}
        with patch.object(service,'generate',generate):
            state=self.post('send',state,id='a'*32,thread=state['thread'],text='I prefer concise replies',consent=True).get_json()
        self.assertEqual(state['turns'][0]['reply'],'Noted.')
        self.assertEqual(len(state['memories']),1)
        self.assertEqual(state['memories'][0]['source'],'chat')
        self.assertEqual(state['memory_suggestions'],[])
        self.assertEqual(self.state('two')['memories'],[])
        self.assertEqual(self.state()['memories'][0]['id'],state['memories'][0]['id'])

    def test_expiry_invalidates_context_and_conflicts_require_choice(self):
        state=self.post('memory_save',self.state(),id='a'*32,content='My favorite tea is green tea',enabled=True,expires_at=service.time.time()+3600,pinned=False).get_json()
        conflict=self.post('memory_save',state,id='b'*32,content='My favorite tea is black tea',enabled=True)
        self.assertEqual(conflict.get_json()['error'],'MEMORY_CONFLICT')
        duplicate=self.post('memory_save',state,id='b'*32,content='My favorite tea is green tea',enabled=True)
        self.assertEqual(duplicate.get_json()['error'],'MEMORY_DUPLICATE')
        replaced=self.post('memory_save',state,id='b'*32,content='My favorite tea is black tea',enabled=True,replaces=['a'*32],expires_at=service.time.time()+3600).get_json()
        self.assertEqual([v['id'] for v in replaced['memories']],['b'*32])
        with patch.object(service.time,'time',return_value=service.time.time()+7200):
            expired=self.state()
        self.assertFalse(expired['memories'][0]['enabled'])
        self.assertGreater(expired['memory_revision'],replaced['memory_revision'])

if __name__=='__main__':unittest.main()


class IdentityAvailability(unittest.TestCase):
    def test_response_classification_preserves_authentication(self):
        from unittest.mock import Mock
        for status in (401, 403, 429, 500, 502, 503, 504, 302):
            with self.subTest(status=status), service.app.test_request_context(headers={'Authorization':'Bearer test'}):
                with patch.object(service.httpx, 'Client') as client:
                    client.return_value.__enter__.return_value.get.return_value = Mock(status_code=status)
                    with self.assertRaises(service.Rejected) as caught:
                        service.identify()
                    self.assertEqual(caught.exception.code, 'LOGIN_REQUIRED' if status in (401,403) else 'AUTH_UNAVAILABLE')
