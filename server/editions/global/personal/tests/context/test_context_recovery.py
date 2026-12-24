# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import hashlib
import json
import sqlite3
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from guduu_personal.context import context_recovery as recovery
from guduu_personal.billing import task_budget


class Rejected(Exception):
    pass


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.account = dict(revision='r', thread='thread', enabled=True)
        fingerprint = hashlib.sha256(task_budget.account_fingerprint(self.account).encode()).hexdigest()
        self.doc = dict(text='Create a waiting goal', conversation_judgment={'needs_planning': True},
                        goal_planning={'goal': {'action': 'draft', 'id': '', 'steps': [{'title': 'Wait'}]}},
                        failure_diagnostic={'stage': 'context_admission', 'code': 'CONTEXT_MESSAGE_LIMIT'})
        self.events = [
            {'event': 'request_started'},
            {'event': 'authorization_snapshot', 'reference_sha256': fingerprint},
            {'event': 'model_dispatched'},
            {'event': 'model_finished', 'status': 'returned'},
            {'event': 'context_rejected', 'status': 'not_dispatched', 'reason': 'CONTEXT_MESSAGE_LIMIT',
             'replay_shape': {'stage': 'assembly'}},
            {'event': 'request_finished', 'status': 'uncertain'}]
        self.c = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.addCleanup(self.c.close)
        self.c.executescript("""
            CREATE TABLE turns(actor,thread,id,status,created,document);
            CREATE TABLE deleted_conversations(actor,id);
            CREATE TABLE personal_execution_trace(actor,turn,id,created,document);
        """)
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',
                       ('owner','thread','turn','uncertain',100,json.dumps(self.doc)))
        for i, event in enumerate(self.events):
            self.c.execute('INSERT INTO personal_execution_trace VALUES(?,?,?,?,?)',
                           ('owner','turn',str(i),i,json.dumps(event)))
        self.host = SimpleNamespace(Rejected=Rejected, unseal=lambda actor, kind, raw: json.loads(raw))
        self.body = dict(action='context_resume', revision='r', thread='thread', id='turn',
                         consent=True, client_surface=None)

    def test_reuses_original_identity_and_planning_without_dispatch(self):
        result = recovery.resume(self.host,self.c,'owner',self.account,self.body)
        self.assertEqual(result['goal_planning'],self.doc['goal_planning'])
        self.assertEqual(result['budget_request']['id'],'turn')
        self.assertEqual(result['budget_request']['text'],self.doc['text'])
        self.assertEqual(result['context_recovery']['source_created'],100)
        self.assertNotIn('failure_diagnostic',result)
        self.assertEqual(self.c.execute('select count(*) from turns').fetchone()[0],1)

    def test_duplicate_pending_or_completed_is_noop(self):
        for state in ('pending','succeeded','privacy_paused'):
            self.c.execute('update turns set status=?',(state,))
            self.assertIsNone(recovery.resume(self.host,self.c,'owner',self.account,self.body))

    def test_unrelated_paused_turns_stay_untouched_and_do_not_block(self):
        for state in ('privacy_paused', 'budget_paused'):
            self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',
                           ('owner','other-thread',state,state,90,'{"sentinel":true}'))
        before = self.c.execute("select * from turns where id!='turn'").fetchall()
        result = recovery.resume(self.host,self.c,'owner',self.account,self.body)
        self.assertEqual(result['budget_request']['id'], 'turn')
        self.assertEqual([tuple(r) for r in before], [tuple(r) for r in
                         self.c.execute("select * from turns where id!='turn'")])
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',
                       ('owner','other-thread','active','pending',90,'{}'))
        with self.assertRaises(Rejected):
            recovery.resume(self.host,self.c,'owner',self.account,self.body)

    def test_owner_revision_thread_and_deletion(self):
        for change in ({'revision':'old'}, {'thread':'other'}, {'consent':False}):
            with self.assertRaises(Rejected):
                recovery.resume(self.host,self.c,'owner',self.account,{**self.body,**change})
        with self.assertRaises(Rejected):
            recovery.resume(self.host,self.c,'other',self.account,self.body)
        self.c.execute("insert into deleted_conversations values('owner','thread')")
        with self.assertRaises(Rejected):
            recovery.resume(self.host,self.c,'owner',self.account,self.body)

    def test_unknown_dispatch_tools_and_changed_authority_fail_closed(self):
        for event in ({'event':'model_dispatched'}, {'event':'model_failed'},
                      {'event':'tool_started'}, {'event':'checkpoint_uncertain'}):
            events=self.events[:-1]+[event,self.events[-1]]
            self.assertFalse(recovery.eligible(self.doc,events,self.account))
        self.assertFalse(recovery.eligible(self.doc,self.events,{**self.account,'enabled':False}))
        self.assertFalse(recovery.eligible(self.doc,self.events[:-1],self.account))
        self.assertFalse(recovery.eligible(self.doc,self.events[2:],self.account))

    def test_attachments_external_tasks_and_missing_plan_cannot_resume(self):
        for key,value in [('attachments',[{'id':'file'}]),('connection_task_id','task'),
                          ('goal_receipt','goal'),('goal_execution_bound',True),
                          ('goal_planning',None)]:
            self.assertFalse(recovery.eligible({**self.doc,key:value},self.events,self.account))

    def test_released_reply_requires_both_readable_journals_and_no_unknown_calls(self):
        with tempfile.TemporaryDirectory() as temp:
            self.host.ROOT = Path(temp)
            doc = {**self.doc, 'context_recovery': {'version': 1}}
            self.assertFalse(recovery.released_reply(self.host, 'owner', 'turn', doc))
            for name in ('subscriptions.sqlite3', 'apple-sandbox-usage.sqlite3'):
                with sqlite3.connect(self.host.ROOT/name) as ledger:
                    ledger.execute('CREATE TABLE paid_calls(owner,task,purpose,status,charged)')
            path = self.host.ROOT/'apple-sandbox-usage.sqlite3'
            with sqlite3.connect(path) as ledger:
                ledger.execute("INSERT INTO paid_calls VALUES('owner','turn','dialogue','released',0)")
            self.assertTrue(recovery.released_reply(self.host, 'owner', 'turn', doc))
            for state, charge in [('unknown',0), ('settled',0), ('released',1), ('reserved',0)]:
                with sqlite3.connect(path) as ledger:
                    ledger.execute('UPDATE paid_calls SET status=?,charged=?',(state,charge))
                self.assertFalse(recovery.released_reply(self.host, 'owner', 'turn', doc))

    def test_failed_before_dispatch_needs_release_proof_and_saved_context_recovery(self):
        doc = {**self.doc, 'context_recovery': {'version':1, 'source_created':100},
               'failure_notice':'unconfirmed', 'failure_diagnostic':None}
        events=self.events[:-1]+[{'event':'model_started'}, {'event':'model_failed'}, self.events[-1]]
        self.assertFalse(recovery.eligible(doc,events,self.account))
        self.assertTrue(recovery.eligible(doc,events,self.account,released_reply=True))
        for bad in ('model_dispatched', 'tool_started', 'checkpoint_uncertain'):
            self.assertFalse(recovery.eligible(doc,events[:-2]+[{'event':bad}]+events[-2:],
                                              self.account,released_reply=True))
        self.assertFalse(recovery.eligible({**doc,'context_recovery':None},events,self.account,released_reply=True))

    def test_recovered_pending_clock_survives_refresh_then_expires_normally(self):
        import ast
        import time
        source = ast.parse((Path(__file__).resolve().parents[2] / 'app.py').read_text())
        expire = next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='expire_pending')
        # The resume UPDATE lives in chat admission; expiry stays in app.py.
        routes = ast.parse((Path(__file__).resolve().parents[2] / 'guduu_personal').joinpath('chat','admission.py').read_text())
        update = next(n for n in ast.walk(routes) if isinstance(n,ast.Call) and n.args
                      and isinstance(n.args[0],ast.Constant)
                      and n.args[0].value == "UPDATE turns SET status='pending',created=?,document=? WHERE actor=? AND id=?")
        doc = {**self.doc,'context_recovery':{'version':1,'source_created':100}}
        seal = lambda actor, identity, value:json.dumps(value)
        scope = dict(c=self.c,actor='owner',identity='turn',doc=doc,resume_doc=doc,time=time,
                     seal=seal,unseal=self.host.unseal,host=SimpleNamespace(time=time,seal=seal))
        # Execute the production resume UPDATE and expiry function, without importing
        # network/configuration initialization from the monolithic application.
        with patch.object(time,'time',return_value=1000):
            eval(compile(ast.Expression(update),'<resume-update>','eval'),scope)
        exec(compile(ast.Module(body=[expire],type_ignores=[]),'<expiry>','exec'),scope)
        with patch.object(time,'time',return_value=1002):
            scope['expire_pending'](self.c,'owner')
        self.assertEqual(self.c.execute('select status from turns').fetchone()[0],'pending')
        with patch.object(time,'time',return_value=1391):
            scope['expire_pending'](self.c,'owner')
        self.assertEqual(self.c.execute('select status from turns').fetchone()[0],'uncertain')
        self.assertEqual(json.loads(self.c.execute('select document from turns').fetchone()[0])['context_recovery']['source_created'],100)
