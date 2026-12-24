# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
import test_sessions as fixture
import goal_worker_health as health
import sys
# The worker imports its runtime app by name; reuse the isolated fixture instance.
with patch.dict(sys.modules,{'app':fixture.service}):
    import goal_followup_worker as worker

class WorkerHealth(unittest.TestCase):
    def setUp(self):
        fixture.Sessions.setUp(self)
        with fixture.service.database() as c:c.execute('DELETE FROM personal_goal_worker')
    def test_failed_pass_does_not_block_reminders_and_health_is_truthful(self):
        with patch.object(worker.goal_automation,'tick',side_effect=ValueError('private secret')),patch.object(worker.goal_execution,'tick',return_value=0),patch.object(worker.goal_followup,'tick',return_value=0),patch.object(worker.goal_notifications,'tick',return_value=1) as reminders:
            result=worker.run_once(fixture.service);reminders.assert_called_once()
        self.assertNotIn('private secret',str(result))
        with fixture.service.database() as c:
            value=health.health(c);self.assertEqual(value['state'],'degraded')
            self.assertEqual(health.health(c,value['last_cycle']+301)['state'],'stale')
            self.assertEqual(value['phone_delivery'],'not_verified')
