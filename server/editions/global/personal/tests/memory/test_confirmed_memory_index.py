# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
from guduu_personal.memory import confirmed_memory_index as index
from guduu_personal.memory import history_recall
from guduu_personal.memory import memory
from guduu_personal.privacy import privacy_memory_transport
import test_sessions


class ConfirmedIndex(unittest.TestCase):
    setUp=test_sessions.Sessions.setUp

    def test_separate_namespaces_correction_forgetting_and_unknown(self):
        host=test_sessions.service
        banks={}
        failing=False
        class Provider:
            def retain(self,actor,epoch,facts):
                if not facts:return
                privacy_memory_transport._admission.get()()
                banks[actor,epoch]=[i['id'] for i in facts]
                if failing:raise index.Unavailable('MEMORY_TRANSPORT_TIMEOUT')
            def delete(self,actor,epoch):
                privacy_memory_transport._admission.get()()
                banks.pop((actor,epoch),None)
            def recall(self,actor,epoch,query):
                return banks[actor,epoch]+['ffffffffffffffffffffffffffffffff']
        def change(actor,content):
            with host.database() as c:
                a=host.account(c,actor)
                body={'id':'1'*32}
                if content:
                    memory.mutate(a,'memory_save',dict(body,content=content,enabled=True))
                else:memory.mutate(a,'memory_delete',body)
                a['history_recall']={'enabled':True,'privacy_token':history_recall.privacy_token(a)}
                host.save(c,actor,a)
                return a['revision']
        def query(actor,revision):
            return [v['content'] for v in index.search(host,actor,'fixture',revision)]
        with patch.object(index,'Hindsight',return_value=Provider()):
            self.assertEqual(query('one',change('one','first')),['first'])
            self.assertEqual(query('two',change('two','second')),['second'])
            retired=list(banks)[0]
            self.assertEqual(query('one',change('one','corrected')),['corrected'])
            self.assertNotIn(retired,banks)
            self.assertEqual(query('one',change('one',None)),[])
            self.assertEqual([k[0] for k in banks],['two'])
            with host.database() as c:
                a=host.account(c,'two')
                a['history_recall']['enabled']=False
                host.save(c,'two',a)
                revision=a['revision']
            self.assertEqual(query('two',revision),[])
            self.assertFalse(banks)
            failing=True
            revision=change('one','unknown outcome')
            with self.assertRaisesRegex(index.Unavailable,'TIMEOUT'):query('one',revision)
            with self.assertRaisesRegex(index.Unavailable,'CLEANUP_REQUIRED'):query('one',revision)

    def test_unconfirmed_delete_is_retried_until_the_bank_is_removed(self):
        host=test_sessions.service
        banks={};fail_delete=[False];deletes=[]
        with host.database() as c:
            c.execute('CREATE TABLE IF NOT EXISTS confirmed_memory_indexes(actor TEXT, epoch TEXT, fingerprint TEXT, state TEXT, PRIMARY KEY(actor,epoch))')
            c.execute("DELETE FROM confirmed_memory_indexes WHERE actor='one'")
        class Provider:
            def retain(self,actor,epoch,facts):
                privacy_memory_transport._admission.get()()
                banks[actor,epoch]=[i['id'] for i in facts]
            def delete(self,actor,epoch):
                privacy_memory_transport._admission.get()()
                deletes.append(epoch)
                if fail_delete[0]:raise index.Unavailable('MEMORY_TRANSPORT_TIMEOUT')
                banks.pop((actor,epoch),None)
            def recall(self,actor,epoch,query):return banks[actor,epoch]
        def change(content):
            with host.database() as c:
                a=host.account(c,'one')
                memory.mutate(a,'memory_save',dict(id='1'*32,content=content,enabled=True))
                a['history_recall']={'enabled':True,'privacy_token':history_recall.privacy_token(a)}
                host.save(c,'one',a)
                return a['revision']
        query=lambda revision:[v['content'] for v in index.search(host,'one','fixture',revision)]
        with patch.object(index,'Hindsight',return_value=Provider()):
            self.assertEqual(query(change('first')),['first'])
            retired=list(banks)[0];deletes.clear();fail_delete[0]=True
            revision=change('corrected')
            with self.assertRaisesRegex(index.Unavailable,'TIMEOUT'):query(revision)
            self.assertIn(retired,banks)
            fail_delete[0]=False
            self.assertEqual(query(revision),['corrected'])
            self.assertNotIn(retired,banks)
            self.assertEqual(deletes,[retired[1],retired[1]])
            with host.database() as c:
                self.assertEqual([r[0] for r in c.execute("SELECT state FROM confirmed_memory_indexes WHERE actor='one'")],['ready'])
            self.assertEqual(query(revision),['corrected']);self.assertEqual(len(deletes),2)


class OperatorRoster(unittest.TestCase):
    def test_exact_confirmed_only_roster_and_invalid_policy(self):
        import hashlib
        import hmac
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from guduu_personal.memory import natural_memory

        key=b'fixture-key'
        server='test.invalid'
        user='@owner:'+server
        owner=hmac.new(key,('personal-v1:'+server+':'+user).encode(),hashlib.sha256).hexdigest()
        peer='2'*64
        env=dict(PERSONAL_MEMORY_MODE='hindsight-candidate',PERSONAL_MEMORY_USERS=user)
        with TemporaryDirectory() as directory, patch.dict(os.environ,env):
            roster=Path(directory)/'actors'
            with patch.object(index,'_COHORT',str(roster)):
                self.assertTrue(index.enabled(owner,key,server))
                roster.write_text('v1\n'+peer+'\n')
                real_stat=os.fstat
                def operator_stat(fd):
                    return SimpleNamespace(st_uid=0,st_mode=real_stat(fd).st_mode)
                with patch.object(index.os,'fstat',side_effect=operator_stat):
                    self.assertTrue(index.enabled(peer,key,server))
                    self.assertFalse(index.enabled(owner,key,server))
                    self.assertFalse(natural_memory.enabled(peer,key,server))
                    roster.chmod(0o666)
                    self.assertFalse(index.enabled(peer,key,server))
                    roster.chmod(0o644)
                    roster.write_text('v1\n'+peer+'\nbroken\n')
                    self.assertFalse(index.enabled(peer,key,server))
                    roster.unlink()
                    roster.symlink_to('/dev/null')
                    self.assertFalse(index.enabled(owner,key,server))
