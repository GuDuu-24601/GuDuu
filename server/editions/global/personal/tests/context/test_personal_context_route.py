# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest import mock

from guduu_personal.channel import main_chat_send
from guduu_personal.context import personal_context_route as route

HITS = (
    '我之前說過我想學吉他，你幫我規劃一下',
    '我們上次聊的那個項目進展怎麼樣',
    '你還記得我上周提到的那本書嗎',
    '我們之前討論的旅行計劃',
    '我的目標進度怎麼樣了',
    '目標進度到哪了',
    '看看我的待辦',
    '明天早上提醒我交報告',
    '到時候通知我',
    'Do you remember what I said about my trip?',
    'I mentioned a book to you last week',
    'What did I say about the budget?',
    'How are my goals going?',
    'Remind me to call mom tomorrow',
    '前に話した旅行の件、覚えてる？',
    '私の目標の進捗を教えて',
    '전에 말한 프로젝트 기억나?',
    '내 목표 진행 상황 알려줘',
)
MISSES = (
    '上次世界杯誰贏了',
    '今天天氣怎麼樣',
    '幫我寫一封感謝信',
    '這首詩的顏色意象是什麼',
    '我的天，這道題怎麼做',
    'NASA 和 NOAA 的 2023 年全球溫度數據差異是什麼',
    'Explain the plan of the Normandy invasion',
    'What is a goal in soccer?',
    'Please remember to be concise',
    'Translate "I told you so" into French',
    '日本の首都はどこですか',
    '한국의 수도는 어디야?',
)


class PersonalContextRoute(unittest.TestCase):
    def test_requests_about_the_owners_history_goals_or_reminders(self):
        for text in HITS:
            self.assertTrue(route.needs(text), text)

    def test_general_questions_stay_on_the_plain_path(self):
        for text in MISSES:
            self.assertFalse(route.needs(text), text)
        self.assertFalse(route.needs(None))

    def test_private_context_send_routes_on_the_owners_words(self):
        from guduu_personal.catalog import app_skill
        from guduu_personal.context import private_chat_context
        for text, app, personal in (('我需要你給我調整下界面顏色', ('appearance-language',), False),
                                    ('我們上次聊的那個項目進展怎麼樣', (), True)):
            messages, _ = private_chat_context.build(
                main_chat_send.visible_messages([], text, private_send=True), [], [])
            request = main_chat_send._request_text(messages)
            self.assertEqual(request, text)
            self.assertEqual(app_skill.partitions(request), app)
            self.assertEqual(route.needs(request), personal)

    def test_requests_about_connected_services_leave_the_plain_path(self):
        for text in ('看下郵件', '幫我看看郵件', '收件箱有新郵件嗎', '我明天有什麼行程', '下午的會議幾點',
                     'Check my inbox', 'any new emails?', "what's on my calendar", 'search Notion for the plan',
                     'メールを確認して', '明日の予定は', '메일 확인해줘', '내일 일정 알려줘'):
            self.assertTrue(route.needs(text), text)
        for text in ('你好', 'hello', '寫一首詩', 'explain sqlite wal mode', 'こんにちは'):
            self.assertFalse(route.needs(text), text)

    def test_mail_request_defers_before_any_model_call(self):
        messages = [{'role': 'system', 'content': main_chat_send.PROMPT}, {'role': 'user', 'content': '看下郵件'}]
        with mock.patch.object(main_chat_send, 'approved_endpoint', side_effect=AssertionError('dispatched')) as gate:
            self.assertIsNone(main_chat_send.answer({}, messages, 'owner', 't', None))
            gate.assert_not_called()

    def test_plain_send_defers_before_any_model_call(self):
        messages = [{'role': 'system', 'content': main_chat_send.PROMPT},
                    {'role': 'user', 'content': '我們上次聊的那個項目進展怎麼樣'}]
        with mock.patch.object(main_chat_send, 'approved_endpoint', side_effect=AssertionError('dispatched')) as gate:
            self.assertIsNone(main_chat_send.answer({}, messages, 'owner', 't', None))
            gate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
