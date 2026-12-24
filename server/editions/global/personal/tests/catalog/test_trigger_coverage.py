# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixed trigger set for Main AI: which requests leave the plain path for the full app context.

Keyword cases must route by keywords alone; router cases (short follow-ups) depend on the
conversation and are covered by the model router, not by these assertions.
"""
import json
from pathlib import Path
import unittest

from guduu_personal.catalog import app_skill

CASES = json.loads((Path(__file__).with_name("main_ai_trigger_set.json")).read_text())["cases"]


class TriggerCoverage(unittest.TestCase):
    def test_set_covers_every_language_and_area(self):
        categories = {c["category"] for c in CASES}
        for name in ("appearance", "language", "sidebar", "ai-preferences", "ideas-goals", "conversations",
                     "connections", "mac-terminal", "account", "navigation", "capability", "follow-up", "outside"):
            self.assertIn(name, categories)
        for c in CASES:
            self.assertIn(c["layer"], ("keyword", "router"))
            self.assertTrue(c["expect"] in app_skill.PARTITIONS or c["expect"] in ("none", "previous"), c)

    def test_app_requests_route_to_their_area(self):
        for c in CASES:
            if c["layer"] == "keyword" and c["expect"] != "none":
                with self.subTest(text=c["text"]):
                    self.assertIn(c["expect"], app_skill.partitions(c["text"]))

    def test_conversation_requests_stay_in_the_plain_path(self):
        for c in CASES:
            if c["expect"] == "none":
                with self.subTest(text=c["text"]):
                    self.assertEqual((), app_skill.partitions(c["text"]))

    def test_keyword_recall_meets_the_target(self):
        app = [c for c in CASES if c["expect"] != "none"]
        hit = [c for c in app if c["layer"] == "keyword"]
        self.assertGreaterEqual(len(hit) / len(app), 0.9)

    def test_code_and_web_requests_do_not_open_the_app(self):
        self.assertEqual((), app_skill.partitions("How do I set up dark mode in React?"))
        self.assertEqual((), app_skill.partitions("CSS 怎麼改按鈕顏色"))
        self.assertIn("appearance-language", app_skill.partitions("把這個App的深色模式打開，不是網頁的"))
        self.assertEqual(("mac-terminal",), app_skill.partitions("在 Mac 終端運行這段 python 代碼"))


if __name__ == "__main__":
    unittest.main()
