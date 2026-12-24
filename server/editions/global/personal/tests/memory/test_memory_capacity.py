# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import unittest
import uuid
from guduu_personal.memory import memory

class MemoryCapacity(unittest.TestCase):
    def body(self, n, content=None):
        return {'id':format(n,'032x'),'content':content or f'Entry {n}', 'enabled':True,'keep_both':True}
    def candidate(self, text):
        return {'id':uuid.uuid4().hex,'content':text,'thread':'thread'}
    def test_free_100_paid_unlimited_and_downgrade_preserves(self):
        a={}
        for n in range(100):memory.mutate(a,'memory_save',self.body(n))
        with self.assertRaises(memory.MemoryError):memory.mutate(a,'memory_save',self.body(100))
        memory.mutate(a,'memory_save',self.body(100),limit=None)
        memory.mutate(a,'memory_save',self.body(0,'Updated first entry'))
        self.assertEqual(len(a['memories']),101)
        memory.mutate(a,'memory_delete',{'id':format(1,'032x')})
        self.assertEqual(len(a['memories']),100)
    def test_trusted_subscription_expiry(self):
        self.assertIsNone(memory.capacity({'status':'active','starts_at':1,'ends_at':101},100))
        self.assertEqual(memory.capacity({'status':'active','starts_at':1,'ends_at':100},100),100)
        self.assertEqual(memory.capacity({'status':'active'},100),100)
        self.assertEqual(memory.capacity({'plan':'pro'},100),100)
    def test_default_extraction_and_explicit_optout(self):
        text='I prefer short replies';a={};c=self.candidate(text)
        saved,pending=memory.auto_extract(a,[c],text,'turn')
        self.assertEqual(saved,[c['id']]);self.assertFalse(pending)
        self.assertEqual(a['memories'][0]['evidence'],text)
        b={'suggestions_enabled':False};before=copy.deepcopy(b)
        self.assertEqual(memory.auto_extract(b,[c],text,'turn'),([],[]));self.assertEqual(b,before)
    def test_disabled_deleted_and_quoted_are_not_auto_restored(self):
        text='I like green tea';a={};body=self.body(1,text);body['enabled']=False
        memory.mutate(a,'memory_save',body)
        memory.auto_extract(a,[self.candidate(text)],text,'turn')
        self.assertFalse(a['memories'][0]['enabled']);self.assertEqual(len(a['memories']),1)
        memory.mutate(a,'memory_delete',{'id':body['id']})
        self.assertEqual(memory.auto_extract(a,[self.candidate(text)],text,'turn'),([],[]))
        c=self.candidate(text);saved,pending=memory.auto_extract({},[c],'He said "'+text+'"','turn')
        self.assertFalse(saved);self.assertEqual(pending,[])
    def test_ambiguous_conflicts_abstain_without_confirmation_and_summary_updates(self):
        a={};memory.mutate(a,'memory_save',self.body(1,'I prefer green tea every morning'))
        c=self.candidate('I prefer black tea every morning');before=copy.deepcopy(a)
        saved,pending=memory.auto_extract(a,[c],c['content'],'turn')
        self.assertFalse(saved);self.assertEqual(pending,[]);self.assertEqual(a,before)
        self.assertEqual(memory.summary('偏好簡潔。具體細節放在後面。'),'偏好簡潔')
        self.assertLessEqual(len(memory.summary('字'*200)),60)

if __name__=='__main__':unittest.main()
