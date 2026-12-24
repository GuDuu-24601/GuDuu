# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner isolation, encrypted bounded metadata and durable failure diagnostics."""
import json
import sqlite3
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.execution import execution_trace as trace
from guduu_personal.billing import usage_transport
import httpx

service=fixture.service


class ExecutionTrace(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self)
        with service.database() as c:
            trace.install(c);c.execute('DELETE FROM personal_execution_trace')

    def send(self, failure=False):
        state=self.state()
        async def generate(*args,**kwargs):
            trace.emit('model_started',reference='fixture')
            trace.emit('context_checked',context={'total_chars':123,'secret':'PRIVATE_PROMPT'})
            trace.emit('model_finished',usage={'total_tokens':12,'secret':'PRIVATE_KEY'},status='returned')
            if failure:raise TimeoutError('PRIVATE_EXCEPTION')
            return 'PRIVATE_REPLY',{}
        with patch.object(service,'generate',generate):
            response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='PRIVATE_REQUEST',consent=True))
        self.assertEqual(response.status_code,200,response.get_json())
        return state

    def test_durable_owner_read_has_no_prompt_reply_key_or_exception(self):
        self.send()
        response=self.call({'action':'execution_trace','turn':'a'*32})
        self.assertEqual(response.status_code,200)
        doc=response.get_json()
        self.assertEqual(doc['status'],'succeeded')
        self.assertEqual(doc['events'][0]['event'],'request_started')
        self.assertEqual(doc['events'][-1]['event'],'request_finished')
        self.assertNotIn('PRIVATE',json.dumps(doc))
        self.assertFalse(doc['diagnostics_are_completion_evidence'])
        self.assertEqual(self.call({'action':'execution_trace','turn':'a'*32},actor='two').status_code,404)
        with service.database() as c:
            raw=c.execute('SELECT document FROM personal_execution_trace').fetchone()[0]
        self.assertNotIn('model_started',raw)
        self.assertIsNone(trace._scope.get())

    def test_failure_is_not_success_and_deleted_thread_is_unavailable(self):
        state=self.send(failure=True)
        result=self.call({'action':'execution_trace','turn':'a'*32}).get_json()
        self.assertEqual(result['status'],'uncertain')
        self.assertEqual(result['events'][-1]['status'],'uncertain')
        with service.database() as c:c.execute('INSERT OR REPLACE INTO deleted_conversations VALUES(?,?,?)',('one',state['thread'],1))
        self.assertEqual(self.call({'action':'execution_trace','turn':'a'*32}).status_code,404)

    def test_retention_and_event_limit(self):
        self.send()
        token=trace.begin(service,'one','a'*32)
        try:
            for _ in range(260):trace.emit('context_checked',context={'total_chars':1})
        finally:trace.end(token)
        self.assertEqual(len(self.call({'action':'execution_trace','turn':'a'*32}).get_json()['events']),256)
        with service.database() as c:c.execute('UPDATE personal_execution_trace SET created=1')
        self.assertEqual(self.call({'action':'execution_trace','turn':'a'*32}).get_json()['events'],[])

    def test_diagnostic_failure_does_not_turn_completed_write_into_retry(self):
        with patch.object(trace,'_emit',side_effect=sqlite3.OperationalError('private disk path')):
            trace.emit('model_finished',status='returned')

    def test_repeated_uncertain_checkpoint_never_calls_provider(self):
        settings={'model':'fixture','key':'fixture','endpoint':'https://fixture.invalid'}
        client=unittest.mock.Mock()
        messages=[{'role':'system','content':'rules'},{'role':'user','content':'request'}]
        with patch.object(usage_transport.task_budget,'checkpoint',return_value={'uncertain':True}):
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError,'TASK_CHECKPOINT_UNCERTAIN'):
                    usage_transport.post(client,settings,messages=messages,max_tokens=100)
        client.post.assert_not_called()

    def test_shape_survives_restart_and_remains_owner_scoped(self):
        from guduu_personal.context import context_budget; import context_replay
        self.send()
        token=trace.begin(service,'one','a'*32)
        try:
            with self.assertRaises(context_budget.ContextLimit):
                context_budget.observe([{'role':'user','content':'PRIVATE_'*5000}],stage='sdk')
        finally:trace.end(token)
        with service.database() as c:
            self.assertNotIn('PRIVATE_',str(c.execute('SELECT document FROM personal_execution_trace').fetchall()))
        result=self.call({'action':'execution_trace','turn':'a'*32}).get_json()
        shape=result['events'][-1]['replay_shape']
        self.assertEqual(context_replay.replay(shape)['outcome'],'CONTEXT_MESSAGE_LIMIT')
        self.assertNotIn('PRIVATE_',json.dumps(result))
        self.assertEqual(self.call({'action':'execution_trace','turn':'a'*32},actor='two').status_code,404)

    def test_idle_retention_removes_expired_deleted_and_orphaned_events(self):
        state=self.send()
        with service.database() as c:
            before=c.execute('SELECT count(*) FROM personal_execution_trace').fetchone()[0]
        self.assertEqual(trace.purge(service),0)
        with service.database() as c:c.execute('UPDATE personal_execution_trace SET created=1')
        self.assertEqual(trace.purge(service),before)
        token=trace.begin(service,'one','a'*32)
        try:trace.emit('context_checked')
        finally:trace.end(token)
        with service.database() as c:c.execute('INSERT OR REPLACE INTO deleted_conversations VALUES(?,?,?)',('one',state['thread'],1))
        self.assertEqual(trace.purge(service),1)
        with service.database() as c:
            c.execute("INSERT INTO personal_execution_trace VALUES('missing','missing','event',?,'opaque')",(trace.time.time(),))
        self.assertEqual(trace.purge(service),1)

    def test_retention_runs_in_worker_and_failure_does_not_block_other_passes(self):
        import sys,importlib
        with patch.dict(sys.modules,{'app':service}):
            worker=importlib.import_module('goal_followup_worker')
        from contextlib import ExitStack
        modules=(worker.connector_writes,worker.scheduled_writes,worker.goal_heartbeat,worker.goal_automation,
                 worker.goal_investigation,worker.goal_execution,worker.goal_replanning,worker.goal_followup,worker.goal_notifications)
        with ExitStack() as stack:
            operations=[stack.enter_context(patch.object(m,'tick',return_value=0)) for m in modules]
            stack.enter_context(patch.object(trace,'purge',side_effect=sqlite3.OperationalError('private')))
            result=worker._run_once(service)
        self.assertEqual(result['states']['diagnostic_retention'],'failed')
        self.assertTrue(all(v=='ok' for k,v in result['states'].items() if k!='diagnostic_retention'))
        for op in operations:op.assert_called_once_with(service)
