# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import asyncio,copy,hashlib,json,sqlite3,unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.execution import execution_replay as tape
import replay_runner
from guduu_personal.execution import agent_loop
service=fixture.service


class OriginalReplay(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self)
        with service.database() as c:
            tape.install(c)
            c.execute('DELETE FROM personal_replay');c.execute('DELETE FROM personal_replay_event')
            c.execute('DELETE FROM deleted_conversations')

    def send(self,enabled=True,error=False):
        state=self.state();calls=[]
        async def generate(*args,**kwargs):
            replies=iter([('<guduu_action>{"tool":"lookup","arguments":{"query":"original"}}</guduu_action>',{'total_tokens':3}),('Original answer',{'total_tokens':4})])
            async def step(messages):
                if error:raise TimeoutError('PRIVATE_EXCEPTION')
                return next(replies)
            def read(arguments):calls.append(arguments);return {'z':{'second':2,'first':1},'text':'PRIVATE_ORIGINAL_TOOL_RESULT','a':'last'}
            tools=[agent_loop.Tool('lookup','Read a fixture',{'query':{'description':'query','required':True}},read)]
            result=await agent_loop.run(step,'PRIVATE_ORIGINAL_SYSTEM',[],args[2],tools,cancelled=lambda:False,validate_final=lambda _:None,out_of_time=lambda:True)
            return result[0],{'total_tokens':7}
        body=dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='PRIVATE_ORIGINAL_INPUT',consent=True)
        if enabled is not None:body['record_replay']=enabled
        with patch.object(service,'generate',generate):result=self.call(body)
        self.assertEqual(result.status_code,200,result.get_json())
        return state,calls

    def bundle(self):return self.call({'action':'execution_replay','turn':'a'*32})

    def test_exact_loop_replay_no_provider_original_handler_or_writes(self):
        _,calls=self.send();self.assertEqual(len(calls),1)
        result=self.bundle();self.assertEqual(result.status_code,200,result.get_json());bundle=result.get_json()
        self.assertIn('PRIVATE_ORIGINAL_SYSTEM',json.dumps(bundle));self.assertIn('PRIVATE_ORIGINAL_TOOL_RESULT',json.dumps(bundle))
        with patch('socket.socket.connect',side_effect=AssertionError('NETWORK')),patch.object(tape,'record',side_effect=AssertionError('WRITE')):
            replay=replay_runner.replay(bundle)
        self.assertEqual([e['value'] for e in bundle['events'] if e['kind']=='loop_clock'],[{'result':True}])
        self.assertEqual(len(replay['loops']),1);self.assertEqual(replay['provider_calls'],0);self.assertEqual(len(calls),1)
        with service.database() as c:
            stored=str([tuple(v) for v in c.execute('SELECT document FROM personal_replay_event')])
        self.assertNotIn('PRIVATE_',stored)
        self.assertEqual(bundle['source_status'],'succeeded')
        self.assertIsNone(tape._scope.get())

    def test_default_off_and_bad_opt_in_rejected(self):
        self.send(enabled=None)
        self.assertEqual(self.bundle().status_code,404)
        with service.database() as c:self.assertEqual(c.execute('SELECT count(*) FROM personal_replay_event').fetchone()[0],0)

    def test_foreign_deleted_forgotten_and_expired_sources_cannot_export(self):
        state,_=self.send()
        self.assertEqual(self.call({'action':'execution_replay','turn':'a'*32},actor='two').status_code,404)
        with service.database() as c:
            a=service.account(c,'one');a['memory_revision']=a.get('memory_revision',0)+1;service.save(c,'one',a)
        self.assertEqual(self.bundle().status_code,404)
        self.assertEqual(tape.purge(service),1)

    def test_delete_and_expiry_remove_all_events(self):
        self.send()
        with service.database() as c:c.execute('UPDATE personal_replay SET expires=1')
        self.assertEqual(self.bundle().status_code,404);self.assertEqual(tape.purge(service),1)
        with service.database() as c:self.assertEqual(c.execute('SELECT count(*) FROM personal_replay_event').fetchone()[0],0)

    def test_incomplete_or_tampered_tape_never_reports_success(self):
        with patch.object(tape,'MAX_EVENTS',2):self.send()
        bundle=self.bundle().get_json();self.assertEqual(bundle['state'],'incomplete')
        with self.assertRaisesRegex(replay_runner.ReplayMismatch,'INCOMPLETE'):replay_runner.replay(bundle)

    def test_request_mismatch_detected_after_archive_checksum_is_recomputed(self):
        self.send();bundle=self.bundle().get_json()
        event=next(e for e in bundle['events'] if e['kind']=='loop_model' and e['value'].get('phase')=='start')
        event['value']['messages'][-1]['content']='changed'
        bundle.pop('sha256');bundle['sha256']=hashlib.sha256(tape.encoded(bundle).encode()).hexdigest()
        with self.assertRaisesRegex(replay_runner.ReplayMismatch,'ORIGINAL_REQUEST_MISMATCH'):replay_runner.replay(bundle)

    def test_changed_tool_protocol_cannot_replay_under_old_identity(self):
        self.send();bundle=self.bundle().get_json()
        start=next(e for e in bundle['events'] if e['kind']=='agent_loop' and e['value'].get('phase')=='start')
        self.assertIn('protocol_sha256',start['value'])
        start['value']['protocol_sha256']='0'*64
        bundle.pop('sha256');bundle['sha256']=hashlib.sha256(tape.encoded(bundle).encode()).hexdigest()
        with self.assertRaisesRegex(replay_runner.ReplayMismatch,'TOOL_PROTOCOL_VERSION_MISMATCH'):
            replay_runner.replay(bundle)

    def test_observed_failure_replays_without_reissuing(self):
        self.send(error=True);bundle=self.bundle().get_json()
        result=replay_runner.replay(bundle)
        self.assertEqual(result['loops'][0]['outcome'],'error')
        self.assertNotIn('PRIVATE_EXCEPTION',json.dumps(bundle))

    def test_storage_failure_does_not_change_reply_into_retry(self):
        self.send(enabled=False)
        with patch.object(tape,'install',side_effect=sqlite3.OperationalError('private')):
            token=tape.begin(service,'one','a'*32,True)
            try:self.assertIsNone(tape._scope.get())
            finally:tape.end(token)

    def test_credentials_excluded_and_exact_http_bytes_retained(self):
        import httpx,base64
        state=self.state()
        raw=b'{"model":"fixture", "messages":[{"role":"user","content":"original"}]}'
        async def generate(*args,**kwargs):
            async def handle(request):
                self.assertEqual(request.content,raw)
                return httpx.Response(200,content=b'{"original_response":true}')
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle),
                event_hooks={'request':[tape.http_request],'response':[tape.http_response]}) as client:
                await client.post('https://fixture.invalid/private-path?secret=PRIVATE_URL',content=raw,headers={'Authorization':'Bearer PRIVATE_CREDENTIAL'})
            return 'done',{}
        with patch.object(service,'generate',generate):
            response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='fixture',consent=True,record_replay=True))
        self.assertEqual(response.status_code,200)
        bundle=self.bundle().get_json()
        request=next(e for e in bundle['events'] if e['kind']=='http_request')
        self.assertEqual(base64.b64decode(request['value']['body_base64']),raw)
        self.assertNotIn('PRIVATE_CREDENTIAL',json.dumps(bundle));self.assertNotIn('PRIVATE_URL',json.dumps(bundle))
        self.assertEqual(response.get_json()['turns'][0]['execution_replay']['state'],'captured')

    def test_any_deleted_history_or_connector_revocation_invalidates_export(self):
        self.send()
        with service.database() as c:
            c.execute("INSERT INTO deleted_conversations VALUES('one','older-history',1)")
        self.assertEqual(self.bundle().status_code,404)
        with service.database() as c:
            c.execute('DELETE FROM deleted_conversations')
            a=service.account(c,'one');a['google_connection']={'generation':2,'status':'disconnected'};service.save(c,'one',a)
        self.assertEqual(self.bundle().status_code,404)

    def test_explicit_delete_cannot_be_undone_by_inflight_append(self):
        self.send()
        result=self.call({'action':'execution_replay_delete','turn':'a'*32})
        self.assertEqual(result.status_code,200)
        token=tape.resume(service,'one','a'*32)
        try:tape.record('delivery',{'status':'late'})
        finally:tape.end(token)
        self.assertEqual(self.bundle().status_code,404)

    def test_invalid_opt_in_does_not_create_turn(self):
        state=self.state()
        result=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='fixture',consent=True,record_replay='true'))
        self.assertEqual(result.status_code,400)
        self.assertEqual(self.state()['turns'],[])

    def test_budget_resume_appends_without_extending_retention_or_recreating_deleted_tape(self):
        self.send()
        with service.database() as c:
            row=c.execute('SELECT * FROM personal_replay').fetchone();expiry=row['expires'];count=row['events']
            c.execute("UPDATE personal_replay SET state='paused'")
        token=tape.begin(service,'one','a'*32,True,resuming=True)
        try:
            self.assertIsNotNone(tape._scope.get());tape.record('request',{'resumed':True});tape.finish('succeeded')
        finally:tape.end(token)
        with service.database() as c:
            row=c.execute('SELECT * FROM personal_replay').fetchone()
            self.assertEqual(row['expires'],expiry);self.assertEqual(row['events'],count+2)
        self.call({'action':'execution_replay_delete','turn':'a'*32})
        token=tape.begin(service,'one','a'*32,True,resuming=True)
        try:self.assertIsNone(tape._scope.get())
        finally:tape.end(token)
        self.assertEqual(self.bundle().status_code,404)
