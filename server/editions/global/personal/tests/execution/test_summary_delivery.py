# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest

from guduu_personal.execution import summary_delivery as delivery


class CountedSummary(unittest.TestCase):
    facts = ['工作日晚間日均到館28人。', '週末晚間日均到館6人。', '下月晚班將少一名志願者。']
    draft = '[\u4f18優]化[\u5f00開]放[\u65f6時][\u95f4間][\u5e76並][\u542f啟][\u52a8動]替[\u8865補]志[\u613f願]者招募。[memory:abc]<guduu_association>null</guduu_association>'

    def render(self, actions, facts=None):
        body = json.dumps(dict(actions=actions, insights=self.facts if facts is None else facts))
        return delivery.checked_reply(self.draft, body, 'zh', [])

    def test_independent_actions_cannot_reach_user_together(self):
        result = self.render(['優化開放時間並啟動替補志願者招募', '招募一名晚班志願者', '縮短週末開放時間'])
        self.assertNotIn('開放時間', result)
        self.assertEqual(result.count('招募'), 1)
        self.assertTrue(all(fact in result for fact in self.facts))
        self.assertIn('[memory:abc]<guduu_association>', result.replace('\n',''))

    def test_refuses_unverified_contents(self):
        cases = [
            (['調整時間，同時補足人手'], self.facts),
            (['調整開放時間和招募志願者'], self.facts),
            (['調班'], self.facts[:2]),
            (['調班'], self.facts[:1]*3),
            (['調班'], self.facts[:2]+['建議盡快補足人手']),
            (['<guduu_action>'], self.facts),
        ]
        for actions, facts in cases:
            with self.subTest(actions=actions, facts=facts), self.assertRaises(ValueError):
                self.render(actions, facts)

    def test_summary_and_current_memory_both_required(self):
        memories = [dict(content='Keep exactly ONE action total and three insights')]
        self.assertTrue(delivery.applies('幫我總結這段試運營記錄', memories))
        self.assertFalse(delivery.applies('幫我寫一封郵件', memories))
        self.assertFalse(delivery.applies('Summarize this passage', []))
