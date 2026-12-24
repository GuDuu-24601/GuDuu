# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import contextlib
import hashlib
import json
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import httpx
from guduu_personal.privacy import privacy_tasks as tasks
from guduu_personal.privacy import privacy_boundary as boundary
from guduu_personal.billing import task_budget
from guduu_personal.billing.usage_transport import MeteredCall

class Rejected(Exception):pass

class PrivacyTaskTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':'synthetic','PERSONAL_UNIFIED_USAGE':'0'})
        self.env.start();self.addCleanup(self.env.stop)
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row;self.addCleanup(self.c.close)
        self.c.execute('CREATE TABLE turns(actor,thread,id,status,document)')
        @contextlib.contextmanager
        def database():yield self.c
        self.account={'revision':'r','thread':'t','enabled':True}
        self.host=SimpleNamespace(database=database,seal=lambda a,k,v:json.dumps(v),unseal=lambda a,k,v:json.loads(v),Rejected=Rejected,account=lambda c,a:self.account)
        self.token=task_budget.begin(self.host,'owner','original');self.addCleanup(task_budget.end,self.token)
        boundary.bind_actor('owner','node');self.addCleanup(boundary.clear_scope)
        self.url='https://fixture.invalid/v1/chat/completions';self.headers={'Authorization':'Bearer synthetic'}
        self.payload={'model':'fixture','messages':[{'role':'system','content':'history and memory'},{'role':'user','content':'attachment extract'}],'max_tokens':100,'stream':False}
        self.state='pending';self.prepares=0
        def gateway(op,body):
            if op=='prepare':
                self.prepares+=1
                return {**body,'id':'review','digest':hashlib.sha256(json.dumps(body['payload'],sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest(),'expires_at':9999999999,'review_required':True,'cloud_sent':False}
            if op=='inspect':return {'digest':self.card['digest'],'state':self.state}
            if op=='approve':self.state='approved';return {'approved':True}
            raise AssertionError(op)
        self.gateway=patch.object(boundary,'gateway',side_effect=gateway);self.gateway.start();self.addCleanup(self.gateway.stop)
    def pause(self):
        with self.assertRaises(tasks.PrivacyPause) as caught:tasks.preflight(self.url,self.headers,self.payload)
        self.card=caught.exception.card
        self.doc={'text':'original','privacy_review':self.card,'budget_context':task_budget.account_fingerprint(self.account),'budget_request':{'action':'send','id':'original'}}
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','t','original','privacy_paused',json.dumps(self.doc)))
    def body(self,action='privacy_confirm'):
        body={'action':action,'revision':'r','thread':'t','id':'original'}
        if action=='privacy_confirm':body.update(review_id='review',digest=self.card['digest'])
        return body
    def test_wait_has_no_reservation_and_preserves_original_task(self):
        journal=Mock();client=Mock();meter=MeteredCall(journal,'scope','owner',task='original',purpose='dialogue',model='fixture')
        with self.assertRaises(tasks.PrivacyPause):meter.post(client,self.url,headers=self.headers,payload=self.payload)
        journal.reserve_tokens.assert_not_called();journal.settle.assert_not_called();client.post.assert_not_called()
    def test_resume_exact_original_and_completed_duplicate_is_noop(self):
        self.pause();doc=tasks.resume(self.host,self.c,'owner',self.account,self.body())
        self.assertEqual(doc['budget_request']['id'],'original')
        tasks.preflight(self.url,self.headers,self.payload);self.assertEqual(self.prepares,1)
        self.c.execute("UPDATE turns SET status='succeeded'")
        self.assertIsNone(tasks.resume(self.host,self.c,'owner',self.account,self.body()))
    def test_context_digest_owner_and_revision_changes_rejected(self):
        self.pause()
        for body in ({**self.body(),'revision':'old'},{**self.body(),'digest':'changed'},{**self.body(),'id':'another'}):
            with self.assertRaises(Rejected):tasks.resume(self.host,self.c,'owner',self.account,body)
        self.account['enabled']=False
        with self.assertRaises(Rejected):tasks.resume(self.host,self.c,'owner',self.account,self.body())
        self.assertEqual(self.state,'pending')
    def test_cancel_removes_checkpoint_and_no_approval(self):
        self.pause();tasks.resume(self.host,self.c,'owner',self.account,self.body('privacy_cancel'))
        self.assertEqual(self.c.execute('SELECT status FROM turns').fetchone()[0],'stopped')
        self.assertEqual(self.c.execute('SELECT count(*) FROM budget_checkpoints').fetchone()[0],0)
        self.assertEqual(self.state,'pending')
    def test_refresh_and_expiry_require_new_review(self):
        self.pause();tasks.resume(self.host,self.c,'owner',self.account,self.body('privacy_refresh'))
        with self.assertRaises(tasks.PrivacyPause):tasks.preflight(self.url,self.headers,self.payload)
        self.assertEqual(self.prepares,2)
        self.state='expired'
        with self.assertRaises(tasks.PrivacyPause):tasks.preflight(self.url,self.headers,self.payload)
        self.assertEqual(self.prepares,3)
    def test_pending_and_spent_never_auto_resume(self):
        self.pause()
        with self.assertRaises(tasks.PrivacyPause):tasks.preflight(self.url,self.headers,self.payload)
        self.state='spent'
        with self.assertRaisesRegex(RuntimeError,'SPENT'):tasks.preflight(self.url,self.headers,self.payload)
    def test_pre_dispatch_consumption_failure_releases_hold(self):
        journal=Mock();client=Mock();meter=MeteredCall(journal,'scope','owner',task='original',purpose='dialogue',model='fixture')
        with patch.object(tasks,'preflight'),patch.object(boundary,'consume_for_dispatch',side_effect=RuntimeError('expired')):
            with self.assertRaisesRegex(RuntimeError,'expired'):meter.post(client,self.url,headers=self.headers,payload=self.payload)
        journal.settle.assert_called_once_with('scope','owner',meter.identity,None,not_dispatched=True)
        client.post.assert_not_called();self.assertFalse(meter.dispatched)
    def test_changed_bounded_payload_releases_hold_for_new_review(self):
        journal=Mock();client=Mock();meter=MeteredCall(journal,'scope','owner',task='original',purpose='dialogue',model='fixture')
        with patch.object(tasks,'preflight',side_effect=[None,tasks.PrivacyPause({'changed':True})]):
            with self.assertRaises(tasks.PrivacyPause):meter.post(client,self.url,headers=self.headers,payload=self.payload)
        self.assertFalse(meter.dispatched);client.post.assert_not_called()
        self.assertTrue(journal.settle.call_args.kwargs['not_dispatched'])
    def test_permit_matches_exact_payload_and_is_one_shot(self):
        request=httpx.Request('POST',self.url,headers=self.headers,json=self.payload)
        response=httpx.Response(200,json={'schema':'sovereign-egress-v1','cloud_sent':False,'payload':self.payload,'digest':hashlib.sha256(json.dumps(self.payload,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()})
        boundary.install_permit((boundary.permit_identity(request,boundary.envelope(request)),response))
        import contextvars
        copied=contextvars.copy_context()
        self.assertEqual(json.loads(boundary.protect(request).content),self.payload)
        with self.assertRaisesRegex(RuntimeError,'SPENT'):copied.run(boundary.protect,request)
        self.assertIsNone(boundary._permit.get())
        boundary.install_permit((boundary.permit_identity(request,boundary.envelope(request)),response))
        changed=httpx.Request('POST',self.url,headers=self.headers,json={**self.payload,'model':'changed'})
        with self.assertRaisesRegex(RuntimeError,'PAYLOAD_CHANGED'):boundary.protect(changed)
        self.assertIsNone(boundary._permit.get())
    def test_expiration_race_suspends_before_dispatch(self):
        journal=Mock();client=Mock();meter=MeteredCall(journal,'scope','owner',task='original',purpose='dialogue',model='fixture')
        with patch.object(tasks,'preflight',side_effect=[None,None,tasks.PrivacyPause({'expired':True})]),patch.object(boundary,'consume_for_dispatch',side_effect=RuntimeError('LOCAL_PRIVACY_REVIEW_REQUIRED')):
            with self.assertRaises(tasks.PrivacyPause):meter.post(client,self.url,headers=self.headers,payload=self.payload)
        client.post.assert_not_called();self.assertFalse(meter.dispatched)
        self.assertTrue(journal.settle.call_args.kwargs['not_dispatched'])
    def test_rotating_tickets_share_review_but_final_transport_auth_remains_exact(self):
        request=boundary._httpx.Request('POST',self.url,headers=self.headers,json=self.payload)
        second=boundary._httpx.Request('POST',self.url,headers={'Authorization':'Bearer renewed-ticket'},json=self.payload)
        with boundary.credential_scope('c'*64):
            self.assertEqual(boundary.envelope(request),boundary.envelope(second))
            boundary.install_permit((boundary.permit_identity(request,boundary.envelope(request)),None))
            with self.assertRaisesRegex(RuntimeError,'PAYLOAD_CHANGED'):boundary.protect(second)
        self.assertNotEqual(boundary.envelope(request),boundary.envelope(second))
    def test_private_checkpoint_not_projected(self):
        self.pause();self.assertNotIn('checkpoint',tasks.project(self.doc,'privacy_paused'))
        self.assertIsNone(tasks.project(self.doc,'succeeded'))

class PrivacyChatTests(unittest.TestCase):
    def test_actual_handler_pauses_and_resumes_same_turn_without_counter_increment(self):
        import test_sessions as fixture
        service=fixture.service
        fixture.Sessions.setUp(self)
        self.call=lambda body=None,actor='one':fixture.Sessions.call(self,body,actor)
        state=self.call().get_json();calls=[]
        card={'schema':'sovereign-egress-v1','id':'review','scope':'a'*64,'target':'https://fixture.invalid/v1/chat/completions','payload':{'model':'fixture','messages':[{'role':'user','content':'reviewed'}]},'digest':'b'*64,'expires_at':9999999999,'review_required':True,'cloud_sent':False,'checkpoint':'c'*64}
        async def generate(*args,**kwargs):
            calls.append(task_budget.task_id('missing'))
            if len(calls)==1:raise tasks.PrivacyPause(card)
            return 'synthetic reply',{}
        with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','PERSONAL_UNIFIED_USAGE':'0'}),patch.object(service,'generate',generate),patch.object(boundary,'gateway',return_value={'approved':True}):
            body={'action':'send','revision':state['revision'],'thread':state['thread'],'id':'a'*32,'text':'synthetic original','consent':True}
            first=self.call(body);self.assertEqual(first.status_code,200,first.get_json());paused=first.get_json()
            self.assertEqual(paused['turns'][0]['status'],'privacy_paused');self.assertFalse(paused['can_send'])
            self.assertNotIn('checkpoint',paused['turns'][0]['privacy_review'])
            with service.database() as c:before=service.account(c,'one')['count']
            confirm={'action':'privacy_confirm','revision':paused['revision'],'thread':paused['thread'],'id':'a'*32,'review_id':'review','digest':'b'*64}
            result=self.call(confirm);self.assertEqual(result.status_code,200,result.get_json())
            done=result.get_json();self.assertEqual(len(done['turns']),1);self.assertEqual(done['turns'][0]['status'],'succeeded')
            self.assertEqual(done['turns'][0]['reply'],'synthetic reply');self.assertEqual(calls,['a'*32,'a'*32])
            self.call(confirm);self.assertEqual(len(calls),2)
            with service.database() as c:self.assertEqual(service.account(c,'one')['count'],before)
