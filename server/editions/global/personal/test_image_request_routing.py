# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest

from guduu_personal.files.image_generation import requested


class ImageRequestRoutingTests(unittest.TestCase):
    def test_background_work_is_not_an_image(self):
        for text in (
            "Change only my daily goal review time to 10 AM in my current time zone. "
            "Keep my quiet hours and background review intervals unchanged. Show me the confirmation card first.",
            "Change the background task interval.",
            "調整背景執行的提醒時間",
        ):
            with self.subTest(text=text):
                self.assertIsNone(requested(text))

    def test_visual_background_edit_still_uses_image_validation(self):
        for text in ("Remove the background.", "Change the background to blue", "去掉背景", "更換照片背景"):
            with self.subTest(text=text):
                self.assertEqual(requested(text), "png")
        self.assertEqual(requested("Change it to blue", [{"kind": "image"}]), "png")
