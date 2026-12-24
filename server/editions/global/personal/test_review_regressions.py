# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Regressions from the December review; all model responses are mocked."""
import itertools
import json
import unittest
from unittest.mock import patch

from guduu_personal.memory import memory
from guduu_personal.memory import natural_memory
import test_history_recall


class MetadataRegression(unittest.TestCase):
    def test_all_metadata_orders_preserve_other_blocks_and_prose(self):
        own = memory.OPEN + '["I like tea"]' + memory.CLOSE
        others = ['<guduu_association>null</guduu_association>',
                  '<guduu_interest_candidates>[]</guduu_interest_candidates>']
        for blocks in itertools.permutations([own, *others]):
            with self.subTest(blocks=blocks):
                reply = 'Before' + ''.join(blocks) + 'After'
                visible, suggestions = memory.suggestions(reply, 'I like tea', {}, 't', 'c')
                self.assertEqual(visible, reply.replace(own, ''))
                self.assertEqual([v['content'] for v in suggestions], ['I like tea'])

    def test_invalid_duplicate_and_unclosed_metadata_do_not_nominate(self):
        valid = memory.OPEN + '["I like tea"]' + memory.CLOSE
        for block in [valid + valid, memory.OPEN + '["I like tea"]',
                      memory.OPEN + 'invalid' + memory.CLOSE]:
            with self.subTest(block=block):
                visible, suggestions = memory.suggestions('Before' + block, 'I like tea', {}, 't', 'c')
                self.assertEqual(visible, 'Before')
                self.assertEqual(suggestions, [])


class NaturalMemoryRegression(unittest.TestCase):
    def analyze(self, content, finish='stop'):
        response = unittest.mock.Mock(status_code=200, content=b'fixture')
        response.json.return_value = {'choices': [{'finish_reason': finish,
            'message': {'content': content}}], 'usage': {'total_tokens': 17}}
        with patch.object(natural_memory.usage_transport, 'post', return_value=response) as call:
            result = natural_memory.analyze({}, 'hello', natural_memory.state({}), [], [])
            self.assertEqual(call.call_count, 1)
            return result

    def test_plain_and_single_fenced_json(self):
        plan = {'kind': 'none', 'facts': [], 'forget': [], 'question': ''}
        raw = json.dumps(plan)
        for content in [raw, '```json\n' + raw + '\n```', '```\n' + raw + '\n```']:
            with self.subTest(content=content):
                self.assertEqual(self.analyze(content), (plan, 17))

    def test_prose_multiple_fences_and_truncation_remain_rejected(self):
        for content in ['Here:\n```json\n{}\n```', '```json\n{}\n```\n```json\n{}\n```', '```json\n{}']:
            with self.subTest(content=content), self.assertRaises(natural_memory.Unavailable):
                self.analyze(content)
        with self.assertRaises(natural_memory.Unavailable):
            self.analyze('{}', 'length')


class RecallRegression(unittest.TestCase):
    setUp = test_history_recall.Recall.setUp
    call = test_history_recall.Recall.call
    state = test_history_recall.Recall.state
    enable = test_history_recall.Recall.enable
    add = test_history_recall.Recall.add
    search = test_history_recall.Recall.search
    def test_excerpt_preserves_raw_source_after_normalization(self):
        self.enable()
        for index, prefix in enumerate(['prefix' + ' \n\t' * 1000,
                                        'ﬃ ' * 1300, '背景\u3000' * 1300]):
            source = prefix + 'ＣＯＢＡＬＴ issue verbatim tail'
            turn = f'{index + 9000:032x}'
            self.add(turn, source, thread='old-' + str(index))
            item = next(v for v in self.search('cobalt') if v['turn'] == turn)
            excerpt = item['original']['text']
            self.assertIn('ＣＯＢＡＬＴ issue', excerpt)
            self.assertIn(excerpt, source)
            with test_history_recall.service.database() as connection:
                account = test_history_recall.service.account(connection, 'one')
                self.assertTrue(test_history_recall.h.fresh(
                    test_history_recall.service, connection, 'one', account, item))
