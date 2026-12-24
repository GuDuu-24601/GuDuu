# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A saved-idea edit must not be hijacked by negated file verbs or prose 'word'."""
import unittest
from guduu_personal.files.generated_files import requested

EDIT = ('Edit my saved idea Museum Comparison ID 11111111-1111-4111-8111-111111111111. '
        'Change only three museum audio guides to four museum audio guides. Keep every other word. '
        'Show the edit confirmation card first; do not save until I confirm. '
        'Do not create a new idea or goal. Reply in English.')

class FileIntent(unittest.TestCase):
    def test_saved_idea_edit_remains_chat(self):
        for text in [EDIT, 'Save my idea and keep every word unchanged.',
                     'Create a goal to learn one word a day.',
                     'Explain the word export.',
                     'Keep every other word. Create an edit confirmation card.',
                     'Do not create a Word file.', "Don't save a PDF.",
                     'Never generate CSV.', '不要生成 Word 文件。',
                     '請勿匯出 PDF。', '無需製作 Excel 文件。']:
            with self.subTest(text=text):self.assertIsNone(requested(text))

    def test_positive_file_commands_still_work(self):
        for text, expected in [('Create a Word document.', 'docx'),
                               ('create a word document', 'docx'),
                               ('Export to word', 'docx'),
                               ('Generate report.md', 'md'),
                               ('下載 PDF', 'pdf'),
                               ('Generate JSON', 'json'),
                               ('Generate a CSV', 'csv'),
                               ('生成兩份 Word 和一份 Excel', 'bundle:docx,docx,xlsx'),
                               ('Generate Word and Excel files', 'bundle:docx,xlsx'),
                               ('Do not create Word. Export PDF instead.', 'pdf'),
                               ('不要生成 PDF；製作 Word 文件', 'docx')]:
            with self.subTest(text=text):self.assertEqual(requested(text), expected)

    def test_bundle_limits_remain_enforced(self):
        with self.assertRaisesRegex(ValueError, 'FILE_BUNDLE_LIMIT'):
            requested('Generate 12 Word files')
        self.assertIsNone(requested('Do not generate 12 Word files'))
