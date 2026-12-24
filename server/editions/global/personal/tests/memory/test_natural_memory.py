# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored candidate contracts; execution requires owner delegation. No real services."""
import copy, os, unittest
from unittest.mock import patch
from guduu_personal.memory import natural_memory as n
from hindsight_adapter import Hindsight


def fact(key='住址',content='我住上海',identifier='a'*32):
    return dict(id=identifier,key=key,content=content,evidence=content,turn='t',created=1,preference=False)

def plan(kind='none',facts=None,forget=None,question=''):
    return dict(kind=kind,facts=facts or [],forget=forget or [],question=question)

class NaturalMemory(unittest.TestCase):
    def test_admission_failure_preserves_actionable_allowance_code(self):
        from guduu_personal.billing.weekly_usage import UsageError
        failure=UsageError('MODEL_FREE_RATE_LIMIT')
        with patch.object(n.usage_transport,'post',side_effect=failure):
            with self.assertRaises(UsageError) as caught:
                n.analyze({},'17加26',self.data,[],[])
        self.assertIs(caught.exception,failure)

    def test_provider_error_stays_private(self):
        with patch.object(n.usage_transport,'post',side_effect=RuntimeError('private provider details')):
            with self.assertRaisesRegex(n.Unavailable,'^MEMORY_ANALYSIS_UNAVAILABLE$'):
                n.analyze({},'17加26',self.data,[],[])

    def test_diagnostics_never_expose_arbitrary_exception_text(self):
        self.assertEqual(n.diagnostic_code(n.Unavailable('MEMORY_INVALID_PLAN')),'MEMORY_INVALID_PLAN')
        self.assertEqual(n.diagnostic_code(n.Unavailable('private provider details')),'none')
        self.assertEqual(n.diagnostic_code(RuntimeError('MEMORY_INVALID_PLAN')),'none')

    def test_memory_model_timeout_has_separate_safe_code(self):
        with patch.object(n.usage_transport,'post',side_effect=n.httpx.ReadTimeout('private endpoint')):
            with self.assertRaisesRegex(n.Unavailable,'^MEMORY_ANALYSIS_TIMEOUT$'):
                n.analyze({},'17加26',self.data,[],[])

    def test_index_timeout_is_not_a_model_failure(self):
        with patch.dict(os.environ,PERSONAL_MEMORY_URL='http://hindsight-candidate:8888',PERSONAL_MEMORY_SERVICE_KEY='test-only'):
            client=Hindsight(b'x'*32)
            with patch.object(n.httpx.Client,'stream',side_effect=n.httpx.ReadTimeout('private endpoint')):
                with self.assertRaisesRegex(n.Unavailable,'^MEMORY_TRANSPORT_TIMEOUT$'):
                    client.recall('a'*64,'a'*32,'question')

    def setUp(self):self.data=n.state({});self.data['facts']=[fact()]
    def test_correction_removes_old_fact_and_rotates_index(self):
        old=self.data['epoch']
        item=dict(key='住址',content='我住杭州',evidence='搬到杭州',replace=['a'*32],preference=False,restore=False)
        changed,_=n.apply(self.data,plan('upsert',[item]),'我已經搬到杭州','new-turn')
        self.assertTrue(changed);self.assertNotEqual(old,self.data['epoch'])
        self.assertEqual(self.data['facts'][0]['content'],'我住杭州');self.assertIn(old,self.data['retired'])
    def test_forget_blocks_automatic_reintroduction(self):
        n.apply(self.data,plan('forget',forget=['a'*32]),'忘掉我的住址','new-turn')
        item=dict(key='住址',content='我住上海',evidence='我住上海',replace=[],preference=False,restore=False)
        changed,_=n.apply(self.data,plan('upsert',[item]),'我住上海','later-turn')
        self.assertFalse(changed);self.assertEqual(self.data['facts'],[])
    def test_unknown_forget_never_deletes_other_facts(self):
        before=copy.deepcopy(self.data)
        changed,question=n.apply(self.data,plan('forget',forget=['b'*32]),'忘掉那個','t')
        self.assertFalse(changed);self.assertTrue(question);self.assertEqual(before,self.data)
    def test_new_epoch_does_not_inherit_old_index_failure(self):
        self.data['index_error']=True
        n.apply(self.data,plan('forget',forget=['a'*32]),'忘掉我的住址','new-turn')
        self.assertFalse(self.data['indexed']);self.assertNotIn('index_error',self.data)
    def test_unconfirmed_bank_delete_is_retried_and_cleared(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from guduu_personal.privacy import privacy_memory_transport
        account={'revision':'r','natural_memory':self.data}
        self.data.update(indexed=True,retired=['b'*32])
        @contextmanager
        def database():yield None
        service=SimpleNamespace(database=database,account=lambda c,actor:account,save=lambda c,actor,a:None)
        calls=[];fail=[True]
        class Client:
            def delete(self,actor,epoch):
                privacy_memory_transport._admission.get()()
                calls.append(epoch)
                if fail[0]:raise n.Unavailable('MEMORY_TRANSPORT_TIMEOUT')
        with self.assertRaisesRegex(n.Unavailable,'TIMEOUT'):n.sync_reviewed_index(service,Client(),'one','r')
        self.assertEqual(self.data['delete_unknown'],'b'*32)
        fail[0]=False
        n.sync_reviewed_index(service,Client(),'one','r')
        self.assertEqual(calls,['b'*32,'b'*32]);self.assertEqual(self.data['retired'],[]);self.assertNotIn('delete_unknown',self.data)
        # An unknown paid index write still requires explicit cleanup.
        self.data['index_error']=True
        with self.assertRaisesRegex(n.Unavailable,'CLEANUP_REQUIRED'):n.sync_reviewed_index(service,Client(),'one','r')
    def test_candidate_requires_exact_account_allowlist(self):
        import hashlib, hmac
        key=b'x'*32;server='matrix.example';user='@first:'+server
        actor=hmac.new(key,('personal-v1:'+server+':'+user).encode(),hashlib.sha256).hexdigest()
        with patch.dict(os.environ,PERSONAL_MEMORY_MODE='hindsight-candidate',PERSONAL_MEMORY_USERS=user):
            self.assertTrue(n.enabled(actor,key,server))
            self.assertFalse(n.enabled('b'*64,key,server))
        with patch.dict(os.environ,PERSONAL_MEMORY_MODE='',PERSONAL_MEMORY_USERS=user):
            self.assertFalse(n.enabled(actor,key,server))
    def test_model_cannot_invent_source_evidence(self):
        item=dict(key='住址',content='我住北京',evidence='invented',replace=['a'*32],preference=False,restore=False)
        with self.assertRaises(n.Unavailable):n.apply(self.data,plan('upsert',[item]),'你好','t')
    def test_index_generated_text_and_unowned_documents_are_never_used(self):
        class Fake:
            def recall(self,*args):return ['foreign-document','a'*32]
        self.data['indexed']=True
        selected,_=n.recall(Fake(),'owner',self.data,'地址')
        self.assertEqual([v['content'] for v in selected],['我住上海'])
    def test_banks_are_owner_bot_epoch_bound(self):
        with patch.dict(os.environ,PERSONAL_MEMORY_URL='http://hindsight-candidate:8888',PERSONAL_MEMORY_SERVICE_KEY='test-only'):
            client=Hindsight(b'x'*32)
            self.assertNotEqual(client.bank('a'*64,'a'*32),client.bank('b'*64,'a'*32))
            self.assertNotEqual(client.bank('a'*64,'a'*32),client.bank('a'*64,'b'*32))
            with self.assertRaises(n.Unavailable):client.bank('../org','a'*32)
    def test_managed_memory_endpoint_is_bound_to_the_configured_dialogue_node(self):
        prefix='https://operator.example/api/oem-nodes/owner'
        with patch.dict(os.environ,PERSONAL_PLATFORM_ENDPOINT=prefix+'/personal-dialogue/v1',
                        PERSONAL_MEMORY_SERVICE_KEY='test-only',PERSONAL_MEMORY_URL=prefix+'/memory'):
            self.assertEqual(Hindsight(b'x'*32).url,prefix+'/memory')
            for url in (prefix.replace('owner','other')+'/memory',prefix.replace('operator','other')+'/memory',
                        prefix+'/memory?query=1',prefix.replace('https:', 'http:')+'/memory'):
                with patch.dict(os.environ,PERSONAL_MEMORY_URL=url),self.assertRaises(n.Unavailable):
                    Hindsight(b'x'*32)

    def test_managed_memory_never_transmits_without_personal_task(self):
        from guduu_personal.privacy import privacy_boundary
        prefix='https://operator.example/api/oem-nodes/owner'
        with patch.dict(os.environ,PERSONAL_PLATFORM_ENDPOINT=prefix+'/personal-dialogue/v1',
                        PERSONAL_MEMORY_SERVICE_KEY='test-only',PERSONAL_MEMORY_URL=prefix+'/memory'), \
                patch.object(privacy_boundary,'required',return_value=True), \
                patch.object(privacy_boundary.privacy_mode,'bridge_file',return_value='/fixture'), \
                patch('socket.socket.connect',side_effect=AssertionError('unexpected network')) as network:
            privacy_boundary.bind_actor('owner','node')
            try:
                with self.assertRaisesRegex(n.Unavailable,'MEMORY_PRIVACY_TASK_REQUIRED'):
                    Hindsight(b'x'*32).recall('a'*64,'b'*32,'test')
            finally:
                privacy_boundary.clear_scope()
            network.assert_not_called()

    def test_secret_not_automatically_saved(self):
        item=dict(key='密碼',content='我的密碼是123456',evidence='密碼是123456',replace=[],preference=False,restore=False)
        changed,_=n.apply(self.data,plan('upsert',[item]),'我的密碼是123456','t')
        self.assertFalse(changed)

if __name__=='__main__':unittest.main()
