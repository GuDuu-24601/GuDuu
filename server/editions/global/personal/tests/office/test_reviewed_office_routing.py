# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest

from guduu_personal.files import generated_files
from guduu_personal.files import file_segments


class ReviewedOfficeRoutingTests(unittest.TestCase):
    def test_reviewed_inputs_are_readable(self):
        for fmt in ("docx", "xlsx", "pptx"):
            with self.subTest(fmt=fmt):
                file = {"kind": "text", "source_format": fmt, "privacy_reviewed": True}
                self.assertIsNone(generated_files.edit_format([file]))
                self.assertEqual(generated_files.prompt(fmt, [file]), generated_files.prompt(fmt, []))
                self.assertTrue(file_segments.requested("create a detailed report", fmt, [file]))
                self.assertIsNone(generated_files.edit_format([file, {"kind": "text"}]))
        self.assertIsNone(generated_files.requested("Return only the deadline weekday from the attached synthetic document."))

    def test_explicit_output_and_existing_edit_source(self):
        self.assertEqual(generated_files.requested("Export the results as CSV"), "csv")
        source = {"kind": "text", "source_format": "docx", "source_turn": "a" * 32}
        self.assertEqual(generated_files.edit_format([source]), "docx")
        with self.assertRaises(ValueError):
            generated_files.edit_format([source, {"kind": "text"}])
