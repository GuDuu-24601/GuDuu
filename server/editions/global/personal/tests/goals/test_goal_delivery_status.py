# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account-local delivery diagnostics and bounded stable-transaction recovery."""
import unittest
from unittest.mock import patch
import httpx
import test_goal_automation as fixture
from guduu_personal.goals import goal_notifications as notices


class DeliveryStatus(unittest.TestCase):
    def setUp(self):fixture.GoalAutomation.setUp(self)
    tearDown=fixture.GoalAutomation.tearDown

    def test_timeout_is_redacted_backed_off_and_reconciled(self):
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','diagnosis','review')
        with patch.object(notices.httpx,'Client') as client:
            http=client.return_value.__enter__.return_value
            http.put.side_effect=httpx.ReadTimeout('secret access token')
            self.assertEqual(notices.tick(self.app,self.now),0)
            with self.app.database() as c:
                data=notices.projection(c,'owner');other=notices.projection(c,'another')
            self.assertEqual(other['recent'],[])
            row=data['recent'][0]
            self.assertEqual(row['error_code'],'network_timeout')
            self.assertEqual(row['retry_at'],self.now+60)
            self.assertNotIn('secret',str(data))
            notices.tick(self.app,self.now+59);self.assertEqual(http.put.call_count,1)
            http.put.side_effect=None;http.put.return_value.json.return_value={'event_id':'$confirmed'}
            self.assertEqual(notices.tick(self.app,self.now+60),1)
            self.assertEqual(http.put.call_args_list[0],http.put.call_args_list[1])
        with self.app.database() as c:data=notices.projection(c,'owner')
        self.assertEqual(data['recent'][0]['attempts'],2)
        self.assertEqual(data['recent'][0]['event_id'],'$confirmed')
        self.assertEqual(data['recent'][0]['error_code'],'')
        self.assertEqual(data['phone_delivery'],'not_verified')

    def test_preference_revocation_cancels_retry_without_network(self):
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','revoke','review')
        with patch.object(notices.httpx,'Client') as client:
            client.return_value.__enter__.return_value.put.side_effect=httpx.ReadTimeout('timeout')
            notices.tick(self.app,self.now)
        with self.app.database() as c:c.execute("DELETE FROM personal_goal_delivery WHERE actor='owner'")
        with patch.object(notices.httpx,'Client') as client:
            notices.tick(self.app,self.now+60);client.assert_not_called()
        with self.app.database() as c:self.assertEqual(notices.projection(c,'owner')['recent'][0]['state'],'cancelled')

    def test_goal_paused_during_membership_lookup_never_sends(self):
        goal=fixture.GoalAutomation.create(self)
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','pause-race','input',goal=goal)
        def pause(*args):
            with self.app.database() as c:
                _,record=fixture.flow.load(self.app,c,'owner',goal)
                record['goal'].update(status='paused',followup_enabled=False)
                fixture.goal_followup.save(self.app,c,'owner',record)
            return ({'owner':'@owner:test','user_id':'@bot:test','access_token':'fixture'},'pair')
        with patch.object(notices.goal_operations,'private_room',side_effect=pause),patch.object(notices.httpx,'Client') as client:
            self.assertEqual(notices.tick(self.app,self.now),0)
            client.assert_not_called()
        with self.app.database() as c:self.assertEqual(notices.projection(c,'owner')['recent'][0]['state'],'cancelled')

    def test_daily_notice_excludes_goals_with_followup_disabled(self):
        goal=fixture.GoalAutomation.create(self)
        with self.app.database() as c:
            notices.enqueue(self.app,c,'owner','daily-muted','daily')
            _,record=fixture.flow.load(self.app,c,'owner',goal)
            record['goal']['followup_enabled']=False
            fixture.goal_followup.save(self.app,c,'owner',record)
        with patch.object(notices.httpx,'Client') as client:
            self.assertEqual(notices.tick(self.app,self.now),0);client.assert_not_called()
        with self.app.database() as c:self.assertEqual(notices.projection(c,'owner')['recent'][0]['state'],'cancelled')
