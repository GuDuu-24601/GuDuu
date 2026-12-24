# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Proposal boundaries. Written for owner-authorized validation; no live services."""
import json
import unittest
from unittest.mock import patch

from guduu_personal.terminal import code_proposal as proposal


class CodeProposalTests(unittest.TestCase):
    def context(self, content='value = 1\n'):
        return {'repository': 'owner/repo', 'commit': 'a' * 40,
                'proposal_files': [{'path': 'main.py', 'content': content}]}

    def answer(self, **edit):
        return json.dumps({'summary': 'Change the value.', 'risks': 'Review callers.',
                           'checks': 'Run unit tests after review; not run.', 'edits': [edit]})

    def test_exact_source_diff_is_bound_to_commit(self):
        text, receipt = proposal.render(self.answer(path='main.py', before='value = 1\n', after='value = 2\n'), self.context())
        self.assertIn('-value = 1', text)
        self.assertIn('+value = 2', text)
        self.assertEqual(receipt['commit'], 'a' * 40)
        self.assertEqual(receipt['state'], 'draft_only')

    def test_unread_path_and_ambiguous_source_are_rejected(self):
        for context, edit in [(self.context(), dict(path='../other.py', before='value = 1\n', after='pass\n')),
                              (self.context('value = 1\nvalue = 1\n'), dict(path='main.py', before='value = 1\n', after='pass\n')),
                              (self.context(), dict(path='main.py', before='1', after='2'))]:
            self.assertIsNone(proposal.render(self.answer(**edit), context)[1])

    def test_partial_json_never_shows_as_valid_patch(self):
        self.assertIsNone(proposal.render('{"edits":', self.context())[1])

    def test_missing_final_newline_is_explicit(self):
        text, receipt = proposal.render(self.answer(path='main.py', before='value = 1', after='value = 2'), self.context('value = 1'))
        self.assertIsNotNone(receipt)
        self.assertIn('\\ No newline at end of file', text)

    def test_complete_sources_use_frozen_diagnostic_commit(self):
        context = {'repository': 'owner/repo', 'commit': 'a' * 40,
                   'files': [{'path': 'main.py', 'content': 'diff excerpt'}], 'truncated': True}
        with patch.object(proposal.github, 'authorize', return_value=('token', '/repos/owner/repo', 'b' * 40)) as auth, \
             patch.object(proposal.github, 'contents', return_value={'kind': 'file', 'content': 'value = 1\n', 'partial': False}) as read:
            prepared = proposal.prepare({}, context, '修改方案 main.py')
            read.assert_called_once_with('token', '/repos/owner/repo', 'a' * 40, 'main.py')
            self.assertEqual(auth.call_count, 2)
            self.assertEqual(prepared['proposal_files'][0]['content'], 'value = 1\n')

    def test_truncated_files_cannot_be_patch_sources(self):
        context = {'repository': 'owner/repo', 'commit': 'a' * 40, 'files': [{'path': 'main.py'}]}
        with patch.object(proposal.github, 'authorize', return_value=('token', '/repos/owner/repo', 'a' * 40)), \
             patch.object(proposal.github, 'contents', return_value={'kind': 'file', 'content': 'partial', 'partial': True}):
            with self.assertRaises(proposal.github.Unavailable):
                proposal.prepare({}, context, '生成補丁 main.py')

    def test_analysis_only_does_not_trigger_proposal(self):
        self.assertFalse(proposal.requested('只分析 PR，不要生成補丁'))
        self.assertTrue(proposal.requested('請修復這個 PR 並生成補丁'))


if __name__ == '__main__':
    unittest.main()
