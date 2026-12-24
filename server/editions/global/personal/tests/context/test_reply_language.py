# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from guduu_personal.context import reply_language as language


class ReplyLanguageTests(unittest.TestCase):
    def test_context_excludes_only_repeated_wrong_answer(self):
        q = 'What is a simple way to remember what I read?'
        rows = [dict(role='user', content=q), dict(role='assistant', content='請試著畫一張圖。'),
                dict(role='user', content='上一條是什麼？'), dict(role='assistant', content='一張圖。'),
                dict(role='user', content=q), dict(role='assistant', content='Try recalling one idea.')]
        self.assertEqual(language.history_for_turn(rows, q, 'en'), rows[2:])
        self.assertEqual(len(rows), 6)

    def test_render_preserves_payload_and_checks_result(self):
        metadata = '<guduu_next_prompt>"繼續"</guduu_next_prompt>'
        card = '```guduu-action\n{"title":"中文"}\n```'
        original = metadata + '\n畫出關係圖。\n' + card
        self.assertTrue(language.mismatch(original, 'en'))
        self.assertEqual(language.checked_prose(original, ['Draw a diagram.'], 'en'),
                         metadata + '\nDraw a diagram.\n' + card)
        for invalid in (['請畫一張圖。'], [], ['Draw. <guduu_action>'], ['ok', 'extra']):
            with self.assertRaises(ValueError):
                language.checked_prose(original, invalid, 'en')

    def test_quoted_source_and_code_are_not_answer_language(self):
        self.assertFalse(language.mismatch('The sign reads “歡迎光臨這家書店”.', 'en'))
        self.assertFalse(language.mismatch('```python\nprint("中文")\n```', 'en'))
        self.assertTrue(language.MULTILINGUAL.search('Give a bilingual explanation.'))
