# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64
import contextlib
import json
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from guduu_personal.privacy import privacy_pairing as pairing

class Rejected(Exception):pass
class PrivacyPairingTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{'GUDUU_REQUIRE_PRIVACY_DEVICE':'1','GUDUU_REQUIRE_LOCAL_PRIVACY':'1'});env.start();self.addCleanup(env.stop)
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row;self.addCleanup(self.c.close)
        @contextlib.contextmanager
        def database():yield self.c
        self.host=SimpleNamespace(SERVER='node.invalid',database=database,account=lambda c,a:{'revision':'revision'},seal=lambda a,k,v:json.dumps(v),unseal=lambda a,k,v:json.loads(v),Rejected=Rejected)
        self.key=Ed25519PrivateKey.generate()
        self.public=base64.b64encode(self.key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode()
    def call(self,action,**extra):return pairing.handle(self.host,'owner',{'action':action,'revision':'revision','device':'device','reviewed':True,**extra})
    def begin(self):return self.call('privacy_pair_begin',public_key=self.public)['challenge']
    def activate(self,challenge):return self.call('privacy_pair_activate',generation=challenge['generation'],signature=base64.b64encode(self.key.sign(base64.b64decode(challenge['challenge']))).decode())
    def proof(self):
        card={'id':'review','digest':'a'*64}
        result=pairing.review(self.host,self.c,'owner',{'thread':'thread','revision':'revision'},'turn',card)
        challenge=result['device_challenges'][0]
        body={'thread':'thread','id':'turn','revision':'revision','review_id':'review','digest':'a'*64}
        body['device_proof']={'device':'device','generation':challenge['generation'],'signature':base64.b64encode(self.key.sign(base64.b64decode(challenge['message']))).decode()}
        return body
    def enroll(self, action, **extra):
        return pairing.handle(self.host, 'owner', dict(action=action, revision='revision', device='device', **extra))
    def test_authenticated_first_registration_without_claiming_manual_review(self):
        challenge=self.enroll('privacy_enroll_begin', public_key=self.public)['challenge']
        signature=base64.b64encode(self.key.sign(base64.b64decode(challenge['challenge']))).decode()
        result=self.enroll('privacy_enroll_activate', generation=challenge['generation'], signature=signature)
        self.assertEqual(result['privacy_pairing']['devices'][0]['state'], 'paired')
        pairing.verify_review(self.host,self.c,'owner',self.proof())
        with self.assertRaises(Rejected):
            self.enroll('privacy_enroll_activate', generation=challenge['generation'], signature=signature)
        self.assertEqual(self.c.execute('SELECT count(*) FROM privacy_device_events').fetchone()[0],2)
    def test_automatic_registration_never_replaces_existing_or_revoked_records(self):
        challenge=self.enroll('privacy_enroll_begin', public_key=self.public)['challenge']
        for state in ('pending','paired','revoked'):
            if state=='paired':self.activate(challenge)
            if state=='revoked':self.call('privacy_pair_revoke',generation=challenge['generation'])
            with self.subTest(state=state),self.assertRaises(Rejected):
                self.enroll('privacy_enroll_begin',public_key=self.public)
        with patch.object(pairing,'binding',return_value='different-binding'),self.assertRaises(Rejected):
            self.enroll('privacy_enroll_begin',public_key=self.public)
    def test_automatic_activation_cannot_bypass_manual_pairing_or_expiry(self):
        challenge=self.begin()
        signature=base64.b64encode(self.key.sign(base64.b64decode(challenge['challenge']))).decode()
        with self.assertRaises(Rejected):
            self.enroll('privacy_enroll_activate',generation=challenge['generation'],signature=signature)
        self.c.execute('DELETE FROM privacy_devices')
        challenge=self.enroll('privacy_enroll_begin',public_key=self.public)['challenge']
        signature=base64.b64encode(self.key.sign(base64.b64decode(challenge['challenge']))).decode()
        with patch.object(pairing.time,'time',return_value=challenge['expires_at']),self.assertRaises(Rejected):
            self.enroll('privacy_enroll_activate',generation=challenge['generation'],signature=signature)
        with self.assertRaises(Rejected):
            self.enroll('privacy_enroll_activate',generation=challenge['generation'],signature=base64.b64encode(b'x'*64).decode())

    def test_pair_then_signed_review_and_revoke(self):
        challenge=self.begin();self.assertEqual(pairing.project(self.host,self.c,'owner')['devices'][0]['state'],'pending')
        self.activate(challenge);body=self.proof();approval=pairing.verify_review(self.host,self.c,'owner',body)
        pairing.check_current(self.host,self.c,'owner',approval)
        self.call('privacy_pair_revoke',generation=challenge['generation'])
        with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',body)
        with self.assertRaisesRegex(RuntimeError,'REVOKED'):pairing.check_current(self.host,self.c,'owner',approval)
        self.assertEqual(self.c.execute('SELECT count(*) FROM privacy_device_events').fetchone()[0],3)
    def test_private_send_signature_binds_file_and_scope(self):
        from hashlib import sha256
        challenge=self.begin(); self.activate(challenge)
        body=dict(self.proof(),text='read')
        file={'id':'a'*32,'digest':'b'*64}
        values=[pairing.SCHEMA,'send-private-context',challenge['binding'],'device',challenge['generation'],
                body['thread'],body['id'],body['revision'],sha256(b'read').hexdigest(),file['id']+'.'+file['digest']]
        body['device_proof']['signature']=base64.b64encode(self.key.sign(json.dumps(values,separators=(',',':')).encode())).decode()
        def verify(files):
            return pairing.verify_review(self.host,self.c,'owner',body,conversation_send=True,selected_files=files)
        self.assertEqual(verify([file])['generation'],challenge['generation'])
        for files in (None,[],[dict(file,id='c'*32)],[dict(file,digest='c'*64)]):
            with self.assertRaises(Rejected):verify(files)

    def test_chat_send_signature_is_distinct_and_bound_to_original_text(self):
        from hashlib import sha256
        challenge=self.begin(); self.activate(challenge)
        body=self.proof()
        body['text']='你好'
        values=[pairing.SCHEMA,'send-current-conversation',challenge['binding'],'device',challenge['generation'],
                body['thread'],body['id'],body['revision'],sha256(body['text'].encode()).hexdigest()]
        with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',body,conversation_send=True)
        body['device_proof']['signature']=base64.b64encode(self.key.sign(json.dumps(values,separators=(',',':')).encode())).decode()
        approval=pairing.verify_review(self.host,self.c,'owner',body,conversation_send=True)
        self.assertEqual(approval['generation'],challenge['generation'])
        with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',body)
        for field in ('id','revision','text','thread'):
            with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',{**body,field:'changed'},conversation_send=True)

    def test_owner_node_task_payload_revision_replay_denied(self):
        self.activate(self.begin());body=self.proof()
        for name in ('thread','id','revision','review_id','digest'):
            with self.subTest(name=name),self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',{**body,name:'different'})
        with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'other',body)
        self.host.SERVER='other.invalid'
        with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',body)
    def test_expired_wrong_key_and_replaced_challenge_denied(self):
        first=self.begin()
        with patch.object(pairing.time,'time',return_value=first['expires_at']),self.assertRaises(Rejected):self.activate(first)
        second=self.begin()
        with self.assertRaises(Rejected):self.activate(first)
        correct=self.key;self.key=Ed25519PrivateKey.generate()
        with self.assertRaises(Rejected):self.activate(second)
        self.key=correct;self.activate(second)
        with self.assertRaises(Rejected):self.activate(second)
    def test_repair_revokes_old_generation_and_changes_are_explicit(self):
        first=self.begin();self.activate(first);body=self.proof()
        other=base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode()
        with self.assertRaises(Rejected) as error:self.call('privacy_pair_begin',public_key=other)
        self.assertEqual(error.exception.args,('PRIVACY_DEVICE_ALREADY_PAIRED',409))
        self.assertEqual(pairing.verify_review(self.host,self.c,'owner',body)['generation'],first['generation'])
        self.call('privacy_pair_revoke',generation=first['generation']);self.begin()
        with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',body)
        with self.assertRaises(Rejected):self.call('privacy_pair_begin',public_key=self.public,reviewed=False)
        self.assertNotIn('public_key',pairing.project(self.host,self.c,'owner')['devices'][0])
    def test_pending_pairing_can_be_restarted_and_stale_binding_replaced(self):
        first=self.begin();second=self.begin()
        self.assertNotEqual(first['generation'],second['generation'])
        self.activate(second)
        with patch.object(pairing,'binding',return_value='rotated-binding'):
            self.assertEqual(self.begin()['binding'],'rotated-binding')
    def test_final_transport_rechecks_revocation_before_gateway_or_provider(self):
        from guduu_personal.privacy import privacy_boundary as boundary
        from guduu_personal.billing import task_budget
        self.activate(self.begin());approval=pairing.verify_review(self.host,self.c,'owner',self.proof())
        self.c.execute('CREATE TABLE turns(actor,id,thread,status,document)')
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','turn','thread','pending',json.dumps({'privacy_device_approval':approval})))
        self.host.account=lambda c,a:{'revision':'revision','thread':'thread','enabled':True}
        token=task_budget.begin(self.host,'owner','turn');boundary.bind_actor('owner','node')
        try:
            task_budget.ensure_dispatch()
            self.call('privacy_pair_revoke',generation=approval['generation'])
            request=boundary._httpx.Request('POST','https://provider.invalid/v1/chat/completions',json={'model':'fixture','messages':[]})
            with patch.dict(os.environ,{'GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':'not-opened'}),patch.object(boundary._httpx,'Client') as gateway:
                with self.assertRaisesRegex(RuntimeError,'REVOKED'):boundary.protect(request)
                gateway.assert_not_called()
        finally:boundary.clear_scope();task_budget.end(token)
    def _dispatch_with(self, doc, background=None):
        from guduu_personal.billing import task_budget
        self.c.execute('CREATE TABLE IF NOT EXISTS turns(actor,id,thread,status,document)')
        self.c.execute('DELETE FROM turns')
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','turn','thread','pending',json.dumps(doc)))
        self.host.account=lambda c,a:{'revision':'revision','thread':'thread','enabled':True}
        token=task_budget.begin(self.host,'owner','turn')
        scope=task_budget.background_scope.set(background) if background else None
        try:task_budget.ensure_dispatch()
        finally:
            if scope is not None:task_budget.background_scope.reset(scope)
            task_budget.end(token)
    def test_full_turn_after_plain_send_defers_uses_the_signed_send_approval(self):
        self.activate(self.begin());approval=pairing.verify_review(self.host,self.c,'owner',self.proof())
        self._dispatch_with({'goal_source_device':approval})
        with self.assertRaisesRegex(RuntimeError,'PRIVACY_DEVICE_REQUIRED'):self._dispatch_with({})
        self.call('privacy_pair_revoke',generation=approval['generation'])
        with self.assertRaisesRegex(RuntimeError,'REVOKED'):self._dispatch_with({'goal_source_device':approval})
    def test_background_work_does_not_borrow_the_send_approval(self):
        from guduu_personal.goals import goal_replanning
        self.activate(self.begin());approval=pairing.verify_review(self.host,self.c,'owner',self.proof())
        with patch.object(goal_replanning,'allowed',return_value=True):
            with self.assertRaisesRegex(RuntimeError,'PRIVACY_DEVICE_REQUIRED'):
                self._dispatch_with({'goal_source_device':approval},background='replanning')
    def test_snapshot_is_readonly_and_missing_proof_rejected(self):
        self.assertEqual(pairing.project(self.host,self.c,'owner')['devices'],[])
        self.assertEqual(self.c.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0],0)
        with self.assertRaises(Rejected):pairing.verify_review(self.host,self.c,'owner',{})

class PairingChatTests(unittest.TestCase):
    def test_authenticated_enrollment_routes_and_account_isolation(self):
        import test_sessions as fixture
        fixture.Sessions.setUp(self)
        with patch.dict(os.environ,{'GUDUU_REQUIRE_PRIVACY_DEVICE':'1','GUDUU_REQUIRE_LOCAL_PRIVACY':'1'}):
            state=fixture.Sessions.call(self).get_json()
            key=Ed25519PrivateKey.generate()
            public=base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode()
            base=dict(revision=state['revision'],device='new-install')
            pending=fixture.Sessions.call(self,dict(base,action='privacy_enroll_begin',public_key=public))
            self.assertEqual(pending.status_code,200,pending.get_json())
            challenge=pending.get_json()['challenge']
            proof=dict(base,action='privacy_enroll_activate',generation=challenge['generation'],signature=base64.b64encode(key.sign(base64.b64decode(challenge['challenge']))).decode())
            self.assertNotEqual(fixture.Sessions.call(self,proof,'two').status_code,200)
            done=fixture.Sessions.call(self,proof)
            self.assertEqual(done.status_code,200,done.get_json())
            self.assertEqual(done.get_json()['privacy_pairing']['devices'][0]['state'],'paired')

    def test_real_handler_encrypted_registration_and_signed_original_task_resume(self):
        import test_sessions as fixture
        from guduu_personal.privacy import privacy_tasks
        service=fixture.service;fixture.Sessions.setUp(self)
        def call(body=None,actor='one'):return fixture.Sessions.call(self,body,actor)
        key=Ed25519PrivateKey.generate();public=base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode()
        with patch.dict(os.environ,{'GUDUU_REQUIRE_PRIVACY_DEVICE':'1','GUDUU_REQUIRE_LOCAL_PRIVACY':'1','PERSONAL_UNIFIED_USAGE':'0'}):
            state=call().get_json();base={'revision':state['revision'],'device':'integration-device','reviewed':True}
            pending=call({**base,'action':'privacy_pair_begin','public_key':public});self.assertEqual(pending.status_code,200,pending.get_json())
            challenge=pending.get_json()['challenge']
            activated=call({**base,'action':'privacy_pair_activate','generation':challenge['generation'],'signature':base64.b64encode(key.sign(base64.b64decode(challenge['challenge']))).decode()})
            self.assertEqual(activated.status_code,200,activated.get_json())
            with service.database() as c:
                raw=c.execute('SELECT document FROM privacy_devices WHERE actor=? AND device=?',('one','integration-device')).fetchone()[0]
                self.assertNotIn(public,raw)
            self.assertEqual(call(actor='two').get_json()['privacy_pairing']['devices'],[])
            card={'schema':'sovereign-egress-v1','id':'review','scope':'a'*64,'target':'https://provider.invalid/v1/chat/completions','payload':{'model':'fixture','messages':[]},'digest':'b'*64,'expires_at':9999999999,'review_required':True,'cloud_sent':False,'checkpoint':'c'*64}
            calls=[]
            async def generate(*args,**kwargs):
                calls.append(1)
                if len(calls)==1:raise privacy_tasks.PrivacyPause(card)
                return 'synthetic paired response',{}
            with patch.object(service,'generate',generate),patch.object(privacy_tasks.boundary,'gateway',return_value={'approved':True}):
                paused=call({'action':'send','revision':state['revision'],'thread':state['thread'],'id':'f'*32,'text':'synthetic','consent':True}).get_json()
                self.assertEqual(paused['turns'][0]['status'],'privacy_paused')
                review=paused['turns'][0]['privacy_review'];proof=next(d for d in review['device_challenges'] if d['device']=='integration-device')
                body={'action':'privacy_confirm','revision':paused['revision'],'thread':paused['thread'],'id':'f'*32,'review_id':'review','digest':'b'*64}
                self.assertEqual(call(body).status_code,400)
                body['device_proof']={'device':'integration-device','generation':proof['generation'],'signature':base64.b64encode(key.sign(base64.b64decode(proof['message']))).decode()}
                done=call(body);self.assertEqual(done.status_code,200,done.get_json())
                self.assertEqual(done.get_json()['turns'][0]['reply'],'synthetic paired response');self.assertEqual(len(calls),2)
