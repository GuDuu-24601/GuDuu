# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The guide paragraphs sent with one question, and what must never be left out."""
import json
import os
import unittest
from unittest.mock import patch

from guduu_personal.catalog import capability_catalog, guide_topics, launch_policy
from guduu_personal.context import context_budget, conversation_judgment
from test_native_capabilities import surface

ANY = {'intent': 'reply', 'task_type': 'general', 'difficulty': 'standard'}
# What an owner would plausibly type, and the opening of a paragraph the answer needs.
NEEDS = {
    '幫我查看郵件': 'For connector requests use', '幫我看一下收件匣': 'For connector requests use',
    'check my mail': 'For “less content about this topic”,', '連接 Notion': 'For connector requests use',
    '每天早上八點給我發一份摘要': 'For a recurring', 'remind me every Monday': 'For a recurring',
    '這個頁面降價了告訴我': 'For "tell me when this page changes', '少推一點這個話題': 'For “less content about this topic”,',
    '建一個收藏夾': 'For a bookmark collection creation request,', '目標進度怎麼樣': 'For a goal-status query,',
    '今天有什麼需要我處理': 'For "what needs me",', '你記得我的生日嗎': 'In private chat, use memory_search',
    '搜一下最新的 AI 新聞': 'For research without links,', '看看 https://example.com': 'For a public page named',
    '幫我在網站上預約': 'When cloud_browser_open is offered', '幫我算一下這個表格': 'When cloud_computer_look is offered,',
    '用終端改代碼': 'For coding, query terminal.local.session', '打開抖音': 'For Douyin,',
    '手機怎麼配對': 'For privacy readiness,', '還剩多少積分': 'When explaining a balance,',
    '為什麼消息發不出去': 'For blocked sending,', 'I cannot send messages': 'For blocked sending,',
}


class GuideTopics(unittest.TestCase):
    def setUp(self):
        self.enterContext(launch_policy.using('development'))
        self.guide = capability_catalog.feature_guide()
        self.paragraphs = [p for p in self.guide.split('\n\n') if p.strip()]
        for var in (context_budget._fixed, context_budget._fallbacks, context_budget._texts, context_budget._free):
            token = var.set(None)
            self.addCleanup(var.reset, token)

    def sent(self, text, judgment=ANY, history=()):
        return '\n\n'.join(guide_topics.select(self.guide, guide_topics.request(text, history), judgment))

    def test_every_listed_opening_is_one_real_paragraph(self):
        for topic, (terms, openings) in guide_topics.TOPICS.items():
            self.assertEqual(list(terms), [t.casefold() for t in terms], topic)
            for opening in openings:
                with self.subTest(opening=opening):
                    self.assertEqual(sum(p.lstrip().startswith(opening) for p in self.paragraphs), 1)

    def test_general_rules_and_new_paragraphs_are_always_sent(self):
        greeting = self.sent('你好')
        for opening in ('The operator release profile', "Handle the owner's request in chat.", 'Use the live catalog below',
                        'Do not infer tool availability', 'Keep local-only material', 'Use active, relevant owner memories'):
            self.assertIn(opening, greeting)
        self.assertLess(len(greeting), 4000)
        shared, _ = guide_topics.select(self.guide + '\n\nA rule nobody has sorted yet.', '你好', ANY)
        self.assertIn('A rule nobody has sorted yet.', shared)

    def test_each_request_gets_the_guidance_it_needs(self):
        for text, opening in NEEDS.items():
            with self.subTest(text=text):
                self.assertIn(opening, self.sent(text))

    def test_follow_up_uses_the_conversation_and_routing_advice(self):
        history = [{'role': 'user', 'content': '幫我看郵件'}, {'role': 'assistant', 'content': '請先授權 Gmail'}]
        self.assertIn('For connector requests use', self.sent('嗯', history=history))
        self.assertNotIn('For connector requests use', self.sent('嗯'))
        self.assertIn('For connector requests use', self.sent('嗯', {**ANY, 'read_services': ['gmail']}))
        self.assertIn('For approved goals,', self.sent('嗯', {**ANY, 'needs_planning': True}))
        self.assertIn('For research without links,', self.sent('嗯', {**ANY, 'web_search': True}))

    def test_uncertain_language_gets_the_whole_guide(self):
        for text, judgment in (('メールを見て', ANY), ('메일 확인해줘', ANY), ('¿Cómo está?', ANY), ('hi', {**ANY, 'reply_language': 'ja'})):
            with self.subTest(text=text):
                self.assertEqual(sorted(self.sent(text, judgment).split('\n\n')), sorted(self.paragraphs))

    def test_prompt_keeps_every_row_and_callers_without_a_request_are_unchanged(self):
        catalog = capability_catalog.project({'enabled': True}, None)
        full = capability_catalog.prompt(catalog, compact=True)
        self.assertIn(self.guide, full)
        small = capability_catalog.prompt(catalog, compact=True, request='你好', judgment=ANY)
        self.assertIn(full.split('\nCatalog: ', 1)[1], small)
        self.assertLess(len(small), len(full) - 20000)
        with launch_policy.using('personal-v1'):
            released = capability_catalog.project({'enabled': True}, None)
            self.assertEqual(capability_catalog.prompt(released, compact=True, request='你好', judgment=ANY),
                             capability_catalog.prompt(released, compact=True))

    def routing(self, text, title):
        seen = []
        class Reply:
            status_code, content = 200, b'{}'
            def json(self): return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(ANY)}}]}
        def post(client, settings, **kw): seen.append(kw['messages']); return Reply()
        device = {**surface(), 'version': 3}
        with patch('guduu_personal.execution.planning_transport.post', side_effect=post):
            conversation_judgment.choose({}, text, [], routing_only=True, client_surface=device, observe_reaction=[].append,
                                         observe_title=title, capabilities=capability_catalog.project({'enabled': True}, device))
        return seen[0][0]['content']

    def test_routing_requests_share_one_long_beginning(self):
        first, second = self.routing('你好', [].append), self.routing('幫我看郵件', None)
        self.assertIn('conversation_title', first)
        self.assertNotIn('conversation_title', second)
        shared = os.path.commonprefix([first, second])
        self.assertIn('\nCatalog: ', shared)
        self.assertGreater(len(shared), 20000)
        self.assertGreater(len(shared), len(first) * .8)


if __name__ == '__main__':
    unittest.main()
