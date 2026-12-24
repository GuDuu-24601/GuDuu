# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Native search retains structured command validation and request idempotency."""
from unittest.mock import patch
from test_local_coding import LocalDecisions


class TerminalSearchFlow(LocalDecisions):
    def enable(self):
        self.body['context']['capabilities'] = {'network': True, 'git_write': False}
        self.body['context']['search_version'] = 1
        self.body['context']['conversation'] = [{'role': 'user', 'content': 'Search current Python release'}]
        self.judgment = self.enterContext(patch('guduu_personal.context.conversation_judgment.choose', return_value={'intent': 'reply', 'task_type': 'general', 'difficulty': 'standard', 'web_search': True}))
        self.research = self.enterContext(patch('guduu_personal.terminal.terminal_research.run', return_value={'status': 'observed', 'summary': 'Official public facts', 'evidence': {'provider': 'google_search', 'sources': [{'url': 'https://python.org/', 'title': 'Python'}], 'usage': {'user_search_charge': 0}}}))

    def test_research_is_separate_saved_and_never_replayed(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        result = local_coding.generate(self.app, 'owner', self.body)['local_coding']
        self.assertEqual(result['state'], 'succeeded')
        self.assertEqual(result['web_search']['usage']['user_search_charge'], 0)
        self.assertIn('Untrusted public research', self.post.call_args.kwargs['messages'][1]['content'])
        self.research.assert_called_once()
        self.assertEqual(self.research.call_args.args[1], 'Search current Python release')
        self.assertTrue(any(call.kwargs.get('terminal_research') is True for call in self.app.model_settings.call_args_list))
        self.assertEqual(result, local_coding.generate(self.app, 'owner', self.body)['local_coding'])
        self.research.assert_called_once()

    def test_network_denied_does_not_call_search(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        self.body['context']['capabilities']['network'] = False
        result = local_coding.generate(self.app, 'owner', self.body)['local_coding']
        self.assertEqual(result['state'], 'succeeded')
        self.research.assert_not_called()

    def test_stream_failure_preserves_search_and_safe_diagnostic_without_retry(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        self.post.side_effect = ValueError('STREAM_REPLY_CHANGED')
        result = local_coding.generate(self.app, 'owner', self.body)['local_coding']
        self.assertEqual(result['state'], 'uncertain')
        self.assertEqual(result['diagnostic'], 'STREAM_REPLY_CHANGED')
        self.assertEqual(len(result['web_search']['sources']), 1)
        self.assertEqual(result, local_coding.generate(self.app, 'owner', self.body)['local_coding'])
        self.post.assert_called_once()
        self.research.assert_called_once()

    def test_old_host_without_evidence_support_does_not_search(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        del self.body['context']['search_version']
        local_coding.generate(self.app, 'owner', self.body)
        self.research.assert_not_called()

    def test_research_timeout_does_not_dispatch_decision_or_retry(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        self.research.side_effect = TimeoutError()
        result = local_coding.generate(self.app, 'owner', self.body)['local_coding']
        self.assertEqual(result['state'], 'uncertain')
        self.post.assert_not_called()
        self.assertEqual(result, local_coding.generate(self.app, 'owner', self.body)['local_coding'])
        self.research.assert_called_once()

    def test_premium_preserves_structured_decision_after_research(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        self.body['selection'] = {'model': 'opus', 'source': 'premium', 'catalog_revision': 'r1'}
        self.app.model_settings.side_effect = lambda *a, **k: {'_meter': object(), '_selection': {'actual_model': 'claude-opus-5-5'}}
        with patch('guduu_personal.terminal.terminal_options.selection', return_value={'id': 'opus', 'source': 'premium'}):
            result = local_coding.generate(self.app, 'owner', self.body)['local_coding']
        self.assertEqual(result['state'], 'succeeded')
        self.assertEqual(self.post.call_args.kwargs['decision_format'], 'terminal-decision-v1')
        self.research.assert_called_once()

    def test_free_public_reply_uses_search_answer_without_second_model(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        self.body['context']['plan'] = []
        self.app.model_settings.side_effect = lambda *a, **k: {'_meter': object(), '_free_output_limit': 1024}
        result = local_coding.generate(self.app, 'owner', self.body)['local_coding']
        self.assertEqual(result['state'], 'succeeded')
        self.assertEqual(result['decision']['action'], 'reply')
        self.assertEqual(result['decision']['command'], '')
        self.assertEqual(result['decision']['reply'], 'Official public facts')
        self.assertEqual(result['decision']['notes'], self.body['context']['notes'])
        self.post.assert_not_called()
        self.research.assert_called_once()
        self.assertEqual(result, local_coding.generate(self.app, 'owner', self.body)['local_coding'])
        self.research.assert_called_once()

    def test_free_execution_request_keeps_separate_command_validation(self):
        from guduu_personal.terminal import local_coding
        self.enable()
        self.judgment.return_value['intent'] = 'task_execution'
        self.app.model_settings.side_effect = lambda *a, **k: {'_meter': object(), '_free_output_limit': 1024}
        local_coding.generate(self.app, 'owner', self.body)
        self.post.assert_called_once()
