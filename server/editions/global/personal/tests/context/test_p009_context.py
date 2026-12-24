# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from copy import deepcopy
from guduu_personal.context.history_compaction import compact_history
from guduu_personal.channel.main_chat_send import visible_messages


class LongConversation(unittest.TestCase):
    def test_compaction_on_both_chat_paths(self):
        facts = {'text': '決定選藍色。預算是 1,245.50 元。', 'reply': '我承諾週五交付。'}
        turns = [facts] + [{'text': '聊聊近況', 'reply': '最近一切順利'} for _ in range(14)]
        original = deepcopy(turns)
        for rows in (compact_history(turns), visible_messages(turns, '繼續')[1:-1]):
            self.assertIn({'role': 'user', 'content': '決定選藍色。\n預算是 1,245.50 元。'}, rows)
            self.assertIn({'role': 'assistant', 'content': facts['reply']}, rows)
            self.assertEqual(rows[-1]['content'], turns[-1]['reply'])
            self.assertLessEqual(len(rows), 20)
        self.assertEqual(turns, original)

    def test_private_receipt_cannot_reenter_plain_history_as_an_excerpt(self):
        turns = [{'text': 'private 1823', 'reply': 'secret', 'memory_refs': ['other']}]
        turns += [{'text': 'hello', 'reply': 'ok'}] * 12
        self.assertNotIn('1823', str(visible_messages(turns, 'hi')))

    def test_newer_correction_wins_at_the_window_boundary(self):
        filler = {'text': 'hello', 'reply': 'ok'}
        old = {'text': 'Budget was 45.', 'reply': 'ok'}
        correction = {'text': 'Correction: budget is 38.', 'reply': 'ok'}
        history = compact_history([old, correction] + [filler] * 9)
        self.assertIn(correction['text'], [row['content'] for row in history])

    def test_compaction_after_private_context_was_supplied_to_every_turn(self):
        protected = dict(memory_refs=[{'id':'sample'}], private_memory_sources=[{'id':'sample'}])
        first = dict(protected, text='We decided on linen. Budget EUR 742.65. I will deliver Thursday.',
                     reply='Private retrieved detail ABC-987.')
        filler = dict(protected, text='Side note: use a light background.', reply='OK.')
        turns = [first] + [filler] * 11
        request = 'Repeat our decision, budget and commitment.'
        messages = visible_messages(turns, request, private_send=True)
        self.assertIn('We decided on linen.\nBudget EUR 742.65.\nI will deliver Thursday.',
                      [row['content'] for row in messages])
        self.assertNotIn('ABC-987', str(messages))
        self.assertNotIn('742.65', str(visible_messages(turns, request)))
        self.assertNotIn('742.65', str(visible_messages([dict(first, attachments=['file'])], request, private_send=True)))

    def test_real_pngs_and_short_prompts_reach_private_vision_request(self):
        import base64
        import hashlib
        import json
        import struct
        from pathlib import Path
        from guduu_personal.context.private_chat_context import build

        root = Path(__file__).resolve().parents[5] / 'docs/main-ai/evaluation/p009'
        cases = json.loads((root / 'cases.json').read_text())
        self.assertEqual(sorted(c['category'] for c in cases), ['error']*3 + ['table']*3 + ['ui']*3)
        for case in cases:
            with self.subTest(case=case['id']):
                raw = (root / case['image']).read_bytes()
                self.assertEqual(raw[:8], b'\x89PNG\r\n\x1a\n')
                width, height = struct.unpack('>II', raw[16:24])
                url = 'data:image/png;base64,' + base64.b64encode(raw).decode()
                file = dict(kind='image', name='fixture.png', id='a'*32, image=url, width=width, height=height)
                messages, bindings = build([{}, {'content': case['prompt']}], [file], [])
                text, image = messages[-1]['content']
                self.assertEqual(json.loads(text['text'])['request'], case['prompt'])
                self.assertNotIn(case['criterion'], text['text'])
                self.assertEqual(image['image_url']['url'], url)
                self.assertEqual(bindings[0][1]['sha256'], hashlib.sha256(raw).hexdigest())
                self.assertEqual(bindings[0][1]['sha256'], case['sha256'])


class ConversationRoute(unittest.TestCase):
    def test_send_receives_early_facts_after_recent_window_rolls(self):
        import test_sessions as fixture
        from unittest.mock import patch

        fixture.Sessions.setUp(self)
        service = fixture.service
        call = lambda body=None: fixture.Sessions.call(self, body)
        state = call().get_json()
        first = 'We decided to use linen. Budget is 142.50.'
        captured = []

        async def generate(settings, history, text, thread, **kwargs):
            captured.append(history)
            return ('I will deliver on Friday.' if text == first else 'Noted.'), {}

        with patch.object(service, 'generate', generate):
            for index, text in enumerate([first] + ['More background.'] * 11 + ['Summarize the agreement.']):
                response = call(dict(action='send', revision=state['revision'], id=format(index+1, '032x'),
                                     thread=state['thread'], text=text, consent=True))
                self.assertEqual(response.status_code, 200)
                state = response.get_json()
        self.assertIn('We decided to use linen.\nBudget is 142.50.', [r['content'] for r in captured[-1]])
        self.assertIn('I will deliver on Friday.', [r['content'] for r in captured[-1]])
