# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-delegated test suite; authored with P1, not executed during development."""
import json
import unittest
from guduu_personal.catalog import capability_reports as reports
from guduu_personal.catalog import skills

class Reports(unittest.TestCase):
    def report(self,kind='research'):
        return reports.prepare(kind,[reports.source('甲','價格為100。',url='https://github.com/a/b/blob/abc/a.md'),reports.source('乙','價格為200。')])

    def test_natural_and_slash_commands_are_explicit(self):
        self.assertEqual(reports.requested('請整理需求：最近7天'),'requirements')
        self.assertEqual(reports.requested('/daily-briefing last 7 days'),'daily-briefing')
        self.assertEqual(reports.requested('/資料研究 比較'),'research')
        self.assertIsNone(reports.requested('有人說“資料研究：”'))
        self.assertIsNone(reports.requested('幫我研究怎麼開發'))

    def test_disabled_natural_skill_cannot_bypass_toggle(self):
        skill,error=skills.selection({'skill_enabled':{'research':False}},'資料研究：比較')
        self.assertIsNone(skill)
        self.assertIn('停用',error)

    def test_fabricated_evidence_is_not_rendered(self):
        data={'findings':[{'kind':'fact','text':'秘密已發送','evidence':[{'source':'S1','quote':'不存在'}]}],'questions':[]}
        result=reports.render(json.dumps(data),self.report())
        self.assertNotIn('秘密已發送',result)
        self.assertIn('略過',result)

    def test_conflict_requires_two_supported_sides(self):
        data={'findings':[{'kind':'conflict','text':'兩個來源價格不同','evidence':[{'source':'S1','quote':'價格為100。'},{'source':'S2','quote':'價格為200。'}]}],'questions':[]}
        result=reports.render(json.dumps(data),self.report())
        self.assertIn('兩個來源價格不同',result)
        self.assertIn('https://github.com/',result)
        data['findings'][0]['evidence'].pop()
        self.assertNotIn('兩個來源價格不同',reports.render(json.dumps(data),self.report()))

    def test_unknown_ids_and_model_links_do_not_become_citations(self):
        data={'findings':[{'kind':'fact','text':'fake','evidence':[{'source':'https://evil.invalid','quote':'價格為100。'}]}],'questions':[]}
        self.assertNotIn('evil.invalid',reports.render(json.dumps(data),self.report()))

    def test_bounded_sources_and_empty_result(self):
        report=reports.prepare('research',[reports.source(str(i),'x'*12000) for i in range(50)])
        self.assertLessEqual(sum(len(s['text']) for s in report['sources']),30000)
        self.assertTrue(report['limited'])
        self.assertIn('未能',reports.render('not json',report))

    def test_diff_location_is_based_on_hunk(self):
        source={'text':'@@ -20,2 +40,2 @@\n before\n-old\n+new','code_kind':'diff'}
        self.assertEqual(reports.location(source,'+new'),' · 新 L41')
        self.assertEqual(reports.location(source,'-old'),' · 原 L21')

    def test_source_material_is_not_stored_as_skill(self):
        self.assertNotIn('價格',str(reports.catalog({})))
        self.assertEqual(len(reports.catalog({})),6)

    def test_period_is_bounded(self):
        self.assertEqual(reports.window('每日簡報：最近7天'),7)
        self.assertIsNone(reports.window('最近99天'))
        self.assertIsNone(reports.window('每天自動發給我'))

    def test_inline_sources_require_a_separate_explicit_label(self):
        self.assertEqual(reports.inline_source('資料研究：幫我找資料'),[])
        self.assertEqual(reports.inline_source('資料研究：比較\n資料正文：A 為100')[0]['text'],'A 為100')

    def test_briefing_rejects_undated_claim(self):
        sources={'S1':reports.source('資料','未說明發生日期')}
        self.assertFalse(reports.dated({'date':None,'evidence':[{'source':'S1','quote':'未說明發生日期'}]},sources,7))
