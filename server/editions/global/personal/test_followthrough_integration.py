# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise actual authenticated chat storage with fixture model responses only."""
from unittest.mock import patch
from test_sessions import Sessions, service
from guduu_personal.goals import goal_followup

class FollowthroughIntegration(Sessions):
    def setUp(self):
        super().setUp()
        with service.database() as c:
            c.execute('DELETE FROM personal_ideas');c.execute('DELETE FROM personal_goal_followups')
    def test_chat_goal_receipt_and_timer_inbox(self):
        first=self.state()
        choice={'intent':'reply','task_type':'general','difficulty':'standard','goal':{'action':'create','id':'','revision':'','title':'Fixture goal','evidence':'test','next_step':'Review the first step','completion_criteria':'Verified outcome','steps':[{'title':'Review first step','criteria':'Reviewed','owner':'user','depends_on':[]}]}}
        with patch.object(service.conversation_judgment,'choose',return_value=choice):
            release,worker,result,body=self.start(first);release.set();worker.join(3)
        current=self.state();self.assertEqual(current['turns'][0]['status'],'succeeded')
        self.assertTrue(current['turns'][0]['goal_receipt'])
        goal_followup.tick(service,now=10**10-(10**10 % 86400)+12*3600)
        self.assertEqual(self.state()['goal_followups'][0]['title'],'Fixture goal')
        self.assertEqual(self.state('other')['goal_followups'],[])
    def test_missing_gmail_scope_produces_structured_connection_card(self):
        first=self.state();choice={'intent':'reply','task_type':'general','difficulty':'standard','connection':'gmail'}
        with patch.object(service.conversation_judgment,'choose',return_value=choice):
            release,worker,result,body=self.start(first);release.set();worker.join(3)
        current=self.state();self.assertEqual(current['turns'][0]['status'],'succeeded')
        self.assertEqual(current['turns'][0]['connection_cards'][0]['action'],'google_gmail_start')
