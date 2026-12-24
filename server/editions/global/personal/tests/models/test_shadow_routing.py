# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import task_routing
from guduu_personal.models import shadow_routing as shadow
from guduu_personal.privacy import privacy_boundary


class Shadow(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {shadow.SWITCH: shadow.VERSION}))
        self.required = self.enterContext(patch.object(privacy_boundary, "required", return_value=False))
        self.route = dict(task_type="coding", policy_version="PRIVATE", reason="task_policy")
        self.advice = dict(intent="reply", task_type="coding", difficulty="standard",
                           history_queries=["PRIVATE"])

    def observe(self, **overrides):
        meter = SimpleNamespace(route_metadata=self.route)
        fields = dict(kind="coding", difficulty="standard", mode="auto", special=False,
                      restricted=False, media=False, constrained=False)
        with task_routing.judgment_scope(self.advice):
            shadow.observe(meter, **{**fields, **overrides})
        self.assertEqual(vars(meter).get("route_metadata"), self.route)
        self.assertNotIn("PRIVATE", json.dumps(getattr(meter, "shadow_route", None)))
        return getattr(meter, "shadow_route", None)

    def test_switch_requires_exact_version(self):
        with patch.dict(os.environ, {shadow.SWITCH: "1"}):
            self.assertIsNone(self.observe())
            self.required.assert_not_called()
        self.assertEqual(self.observe()["candidate"], "complex")

    def test_holds_precede_scoring(self):
        for key, value, reason in [
            ("mode", "manual", "manual"), ("special", True, "special_lane"),
            ("media", True, "modality"), ("restricted", True, "privacy"),
            ("constrained", True, "cloud_constraint"), ("kind", "general", "incomplete"),
        ]:
            result = self.observe(**{key: value})
            self.assertEqual(result["reason"], reason)
            self.assertIsNone(result["candidate"])
        self.required.return_value = True
        self.assertEqual(self.observe()["reason"], "privacy")
        self.required.return_value = False
        self.route["reason"] = "privacy_budget_policy"
        self.assertEqual(self.observe()["reason"], "cloud_constraint")
        self.advice["unavailable_capabilities"] = ["example"]
        self.assertEqual(self.observe()["reason"], "capability")

    def test_advice_is_scoped_and_bounded(self):
        self.advice.update(read_services=["drive"])
        self.assertEqual(self.observe()["strategy"], "tool_sequence")
        self.advice.update(read_services=[], needs_planning=True, difficulty="expert")
        self.assertEqual(self.observe(difficulty="expert")["strategy"], "evidence_analysis")
        self.advice.update(needs_planning=False)
        self.assertEqual(self.observe(difficulty="expert")["strategy"], "independent_review")
        self.assertIsNone(shadow.projection(dict(self.observe(), reason="PRIVATE")))
        self.assertIsNone(shadow.projection(dict(self.observe(), candidate=[])))
        self.assertIsNone(shadow.compare("PRIVATE", "standard"))
