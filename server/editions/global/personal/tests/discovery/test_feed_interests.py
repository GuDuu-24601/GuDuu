# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import json
import unittest
from guduu_personal.discovery import feed_interests as f
from guduu_personal.accounts import personalization as p

class InterestTests(unittest.TestCase):
    text='我長期想用AI製作動畫短片，想持續關注角色一致性。'
    def enabled(self):
        a={'revision':'old','memories':[{'enabled':False,'content':'unchanged'}]}
        f.mutate(a,dict(action='interest_preferences',revision='old',enabled=True))
        return a
    def extract(self, rows=None):
        if rows is None: rows=[dict(name='AI動畫短片的角色一致性',reason='你明確表示想持續關注',evidence='想持續關注角色一致性')]
        return f.extract('正常回答'+f.OPEN+json.dumps(rows,ensure_ascii=False)+f.CLOSE,self.text,'turn','thread',True)
    def test_starts_empty_without_taxonomy(self):
        self.assertEqual(f.projection({})['suggestions'],[])
        self.assertTrue(f.projection({})['enabled']);self.assertIn('NO predefined taxonomy',f.prompt({}))
        self.assertFalse(f.projection({'feed_interest_discovery':{'enabled':False}})['enabled'])
        self.assertEqual(f.prompt({'feed_interest_discovery':{'enabled':False}}),'')
        self.assertIn('NO predefined taxonomy',f.prompt(self.enabled()))
    def test_proposal_accept_edit_shared_context(self):
        a=self.enabled();visible,rows=self.extract()
        self.assertEqual(visible,'正常回答');self.assertTrue(f.retain(a,rows,a['feed_interest_discovery']['epoch']))
        self.assertTrue(p.snapshot(a)['personal'][0]['feed'])
        f.mutate(a,dict(action='interest_accept',revision=a['revision'],id=rows[0]['id'],name='動畫角色一致性'))
        tag=p.snapshot(a)['personal'][0]
        self.assertTrue(tag['feed'] and tag['enabled']);self.assertIn('動畫角色一致性',p.with_context(a,[])[0]['content'])
        self.assertEqual(a['memories'],[{'enabled':False,'content':'unchanged'}]);self.assertEqual(f.projection(a)['suggestions'],[])
        self.assertEqual(p.snapshot({})['personal'],[])
    def test_disable_and_epoch_discard_inflight(self):
        a=self.enabled();epoch=a['feed_interest_discovery']['epoch'];_,rows=self.extract()
        f.mutate(a,dict(action='interest_preferences',revision=a['revision'],enabled=False))
        self.assertFalse(f.retain(a,rows,epoch))
        f.mutate(a,dict(action='interest_preferences',revision=a['revision'],enabled=True))
        self.assertFalse(f.retain(a,rows,epoch))
    def test_dedup_reject_and_no_resurrection(self):
        a=self.enabled();_,rows=self.extract();epoch=a['feed_interest_discovery']['epoch']
        self.assertTrue(f.retain(a,rows+rows,epoch));self.assertEqual(len(f.projection(a)['learned']),1)
        f.mutate(a,dict(action='interest_reject',revision=a['revision'],id=rows[0]['id']))
        self.assertEqual(p.snapshot(a)['personal'],[])
        self.assertFalse(f.retain(a,rows,epoch));self.assertIn(rows[0]['name'],f.prompt(a))
    def test_untrusted_and_truncated_metadata(self):
        for value in ({},[dict(name='invented',reason='x',evidence='not in user text')],[dict(name='<script>',reason='x',evidence='角色一致性')],[dict(name='x',reason='x',evidence='角色一致性',action='run')]):
            visible,rows=self.extract(value);self.assertEqual(visible,'正常回答');self.assertEqual(rows,[])
        self.assertEqual(f.extract('正常回答'+f.OPEN+'broken',self.text,'t','r',True),('正常回答',[]))
        _,rows=self.extract();reply='答覆'+f.OPEN+json.dumps(rows)+f.CLOSE
        self.assertEqual(f.extract(reply,self.text,'t','r',False),('答覆',[]))
    def test_invalid_accept_is_atomic(self):
        a=self.enabled();_,rows=self.extract();f.retain(a,rows,a['feed_interest_discovery']['epoch']);before=copy.deepcopy(a)
        with self.assertRaises(ValueError):f.mutate(a,dict(action='interest_accept',revision=a['revision'],id=rows[0]['id'],name='x'*41))
        self.assertEqual(a,before)

    def test_profile_delete_suppresses_automatic_rediscovery(self):
        a=self.enabled();_,rows=self.extract();f.retain(a,rows,a['feed_interest_discovery']['epoch'])
        p.update(a,'personal',[])
        self.assertFalse(f.retain(a,rows,a['feed_interest_discovery']['epoch']))
        self.assertEqual(f.projection(a)['learned'],[])
    def test_capacity_preserves_manual_tags(self):
        a=self.enabled()
        import uuid
        p.update(a,'personal',[dict(id=uuid.uuid4().hex,name='Topic '+str(i),enabled=True,feed=True) for i in range(20)])
        _,rows=self.extract();self.assertFalse(f.retain(a,rows,a['feed_interest_discovery']['epoch']))
        self.assertEqual(len(p.snapshot(a)['personal']),20)

if __name__=='__main__':unittest.main()
