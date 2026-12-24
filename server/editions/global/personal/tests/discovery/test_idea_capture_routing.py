# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Routing and persistence regressions from the Apple v3 simulator acceptance."""
import json
import unittest
from unittest.mock import Mock, patch
from test_main_ai_p1 import ChatPlanning, service, judgment
from test_native_capabilities import surface

class RoutingPrompt(unittest.TestCase):
    def test_apple_route_separates_retention_and_execution(self):
        response=Mock(status_code=200,content=b'fixture')
        response.json.return_value={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({**judgment.fallback(),'needs_planning':True})}}]}
        with patch.object(judgment.usage_transport,'post',return_value=response) as post:
            route=judgment.choose({},'A new walking idea, not a goal or permission to execute',[],client_surface={**surface(),'version':3},routing_only=True)
        prompt=post.call_args.kwargs['messages'][0]['content']
        self.assertIn('DOES NOT exclude idea retention',prompt)
        self.assertIn('explicit do not save/remember/record',prompt)
        self.assertIn('not native save cards',prompt)
        self.assertTrue(route['needs_planning']);self.assertEqual(route['intent'],'reply')


class IdeaCaptureRouting(ChatPlanning):
    def setUp(self):
        super().setUp()
        with service.database() as c:c.execute('DELETE FROM attachments')

    def test_real_model_fixture_persists_idea_without_goal(self):
        # Captured from the real model with the Apple v3 surface and live catalog.
        text='A separate new idea called Routing Walks. Compare three walking routes on one page, record three accessibility observations, and suggest exactly ONE route to try in total. This is an idea only, not a goal or authorization to execute anything.'
        idea={'text':'Routing Walks\nCompare three walking routes on one page, record three accessibility observations, and suggest exactly ONE route to try in total.','evidence':text.split(' This is')[0]}
        row,plan=self.send(text,{**judgment.fallback(),'needs_planning':True},lambda *a,**kw:dict(goal=None,idea=idea,goal_execution=None))
        plan.assert_called_once();self.assertIsNotNone(row['idea_receipt'])
        self.assertIsNone(row['goal_receipt']);self.assertNotIn('guduu-action',row['reply'])
        with service.database() as c:
            items=service.goal_followup.idea_context(service,c,'one')
            self.assertEqual(len(items),1);self.assertEqual(items[0]['text'],idea['text'])
            self.assertEqual(service.goal_followup.context(service,c,'one',''),[])

    def test_explicit_no_save_keeps_storage_empty(self):
        row,plan=self.send('Only discuss this idea, do not save or remember anything: compare three walking routes.',judgment.fallback(),lambda *a,**kw:None)
        plan.assert_not_called();self.assertIsNone(row['idea_receipt'])
        with service.database() as c:self.assertEqual(service.goal_followup.idea_context(service,c,'one'),[])
