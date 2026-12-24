# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
import httpx
from guduu_personal.terminal import terminal_research as research


class TerminalResearch(unittest.TestCase):
    def test_requires_both_explicit_native_network_and_semantic_need(self):
        for context in ({}, {'capabilities': {}}, {'capabilities': {'network': False}}, {'capabilities': {'network': 1}}):
            self.assertFalse(research.permitted(context, {'web_search': True}))
        self.assertFalse(research.permitted({'capabilities': {'network': True}}, {}))
        self.assertTrue(research.permitted({'search_version': 1, 'capabilities': {'network': True}}, {'web_search': True}))

    def test_unsupported_model_never_dispatches_or_claims_research(self):
        with patch.object(research, 'post') as post:
            result = research.run({}, 'Look up Python')
        post.assert_not_called()
        self.assertEqual(result['status'], 'unavailable')
        self.assertIsNone(result['evidence'])

    def response(self, **change):
        evidence = {'provider': 'google_search', 'sources': [{'url': 'https://python.org/', 'title': 'Python'}], 'search_entry_point': '<style>test</style>', 'usage': {'user_search_charge': 0}}
        value = {'choices': [{'finish_reason': 'stop', 'message': {'content': 'Public evidence'}}], 'usage': {'web_search': evidence}}
        value.update(change)
        return httpx.Response(200, json=value)

    def test_one_call_preserves_sources_and_keeps_display_html_out_of_decision(self):
        with patch.object(research, 'post', return_value=self.response()) as post:
            result = research.run({'_web_search': True}, 'Look up current Python')
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs['messages'][1]['content'], 'Look up current Python')
        self.assertNotIn('decision_format', post.call_args.kwargs)
        self.assertIn('https://python.org/', research.decision_context(result))
        self.assertNotIn('<style>', research.decision_context(result))
        self.assertEqual(result['evidence']['usage']['user_search_charge'], 0)

    def test_unknown_or_timeout_is_not_retried(self):
        for error in (TimeoutError(), ValueError('provider')):
            with patch.object(research, 'post', side_effect=error) as post:
                with self.assertRaises(type(error)):
                    research.run({'_web_search': True}, 'Look up current Python')
                post.assert_called_once()

    def test_source_less_answer_cannot_enter_terminal_as_verified_research(self):
        value = self.response().json()
        value['usage']['web_search']['sources'] = []
        with patch.object(research, 'post', return_value=httpx.Response(200, json=value)) as post:
            result = research.run({'_web_search': True}, 'Look up current Python')
        post.assert_called_once()
        self.assertEqual(result['status'], 'unavailable')
        self.assertNotIn('Public evidence', research.decision_context(result))
        self.assertEqual(result['evidence']['usage']['user_search_charge'], 0)

    def test_missing_search_receipt_fails_closed(self):
        with patch.object(research, 'post', return_value=self.response(usage={})):
            with self.assertRaisesRegex(ValueError, 'UNCONFIRMED'):
                research.run({'_web_search': True}, 'Look up current Python')
