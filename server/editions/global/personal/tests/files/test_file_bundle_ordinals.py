# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest

from guduu_personal.files.file_bundle import requested


class FileBundleOrdinalTests(unittest.TestCase):
    def test_numbered_deliverables_are_not_quantities(self):
        for text in (
            '生成兩份獨立可下載文件。第一份 Word DOCX，文件名 wuqiao_agenda.docx。第二份 Excel XLSX，文件名 wuqiao_actual_income.xlsx。',
            '第一份 Word，第二份 Excel，第三份 PPT',
            '第1份 Word，第2份 Excel，第3份 PowerPoint',
        ):
            with self.subTest(text=text):
                expected = 'bundle:docx,xlsx,pptx' if 'PPT' in text or 'PowerPoint' in text else 'bundle:docx,xlsx'
                self.assertEqual(requested(text), expected)
        self.assertIsNone(requested('生成 Excel 作為第二份文件'))
        self.assertIsNone(requested('第12份 Excel 文件'))

    def test_real_quantities_and_limits_are_preserved(self):
        self.assertEqual(requested('一份 Word 和兩份 Excel'), 'bundle:docx,xlsx,xlsx')
        self.assertEqual(requested('生成 2 份 Word 文件'), 'bundle:docx,docx')
        with self.assertRaisesRegex(ValueError, 'FILE_BUNDLE_LIMIT'):
            requested('生成四份 Excel')
        with self.assertRaisesRegex(ValueError, 'FILE_BUNDLE_LIMIT'):
            requested('生成 12 份 Word')


if __name__ == '__main__':
    unittest.main()
