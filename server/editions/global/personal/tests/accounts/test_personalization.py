# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import unittest
from guduu_personal.accounts import personalization as p

class PersonalizationTests(unittest.TestCase):
    def tag(self, name='iOS', enabled=True, feed=False):
        return {'id':'a'*32,'name':name,'enabled':enabled,'feed':feed}

    def test_defaults_are_not_shared(self):
        a={};v=p.snapshot(a);v['personal'].append(self.tag())
        self.assertEqual(p.snapshot(a)['personal'],[])

    def test_update_preserves_other_sections_memory_and_rules(self):
        a={'revision':'old','memories':[{'enabled':False,'content':'leave disabled'}], 'personal_rules':{'enabled':False,'text':'keep'}}
        before=copy.deepcopy(a)
        p.update(a,'work',[self.tag()])
        self.assertNotEqual(a['revision'],'old')
        self.assertEqual(a['memories'],before['memories'])
        self.assertEqual(a['personal_rules'],before['personal_rules'])
        self.assertEqual(p.snapshot(a)['personal'],[])
        self.assertEqual(p.snapshot(a)['style'],p.defaults()['style'])

    def test_noop_keeps_revision(self):
        a={'revision':'old'}
        self.assertFalse(p.update(a,'personal',[]))
        self.assertEqual(a['revision'],'old')

    def test_tags_reject_duplicates_controls_and_unexpected_fields(self):
        invalid=[[self.tag(),self.tag()], [self.tag('bad\nname')], [dict(self.tag(),permissions='all')], [self.tag('a'*41)], [self.tag(' iOS')], [dict(self.tag(),enabled=1)]]
        for value in invalid:
            with self.subTest(value=value),self.assertRaises(ValueError):p.validate('work',value)
        with self.assertRaises(ValueError):p.validate('work',[self.tag()]*21)

    def test_style_rejects_unknown_values_and_fields(self):
        with self.assertRaises(ValueError):p.validate('style',{'tone':'natural'})
        with self.assertRaises(ValueError):p.validate('style',dict(p.defaults()['style'],initiative='execute'))
        with self.assertRaises(ValueError):p.validate('unknown',[])

    def test_failed_update_does_not_mutate_account(self):
        a={'revision':'old'}
        with self.assertRaises(ValueError):p.update(a,'work',[self.tag('')])
        self.assertEqual(a,{'revision':'old'})

    def test_pause_excluded_feed_opt_out_still_context(self):
        a={};p.update(a,'work',[self.tag()]);p.update(a,'personal',[self.tag('secret hobby',enabled=False)])
        context=p.with_context(a,[])[0]['content']
        self.assertIn('iOS',context);self.assertNotIn('secret hobby',context)
        self.assertIn('do not authorize',context)

    def test_order_roundtrips_and_account_isolation(self):
        a={};b={};tags=[self.tag('first'),dict(self.tag('second'),id='b'*32)]
        p.update(a,'personal',tags[::-1])
        self.assertEqual(p.snapshot(a)['personal'][0]['name'],'second')
        self.assertEqual(p.snapshot(b),p.defaults())
        tags[1]['name']='changed outside'
        self.assertEqual(p.snapshot(a)['personal'][0]['name'],'second')

    def test_extended_style_roundtrip_and_context(self):
        a = {}
        value = dict(p.defaults()['style'], emoji='none', structure='prose')
        p.update(a, 'style', value)
        self.assertEqual(p.snapshot(a)['style'], value)
        self.assertIn('"emoji": "none"', p.with_context(a, [])[0]['content'])
        with self.assertRaises(ValueError):
            p.validate('style', dict(value, structure='execute'))

    def test_old_client_style_receipt_remains_exact(self):
        a = {}
        legacy = {'tone': 'direct', 'detail': 'concise', 'initiative': 'balanced'}
        p.update(a, 'style', legacy)
        self.assertEqual(p.snapshot(a)['style'], legacy)
        with self.assertRaises(ValueError):
            p.validate('style', None)

if __name__=='__main__':unittest.main()
