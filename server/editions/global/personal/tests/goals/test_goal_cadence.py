# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Adaptive review boundaries, timezone and foreground-priority regression tests."""
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch
from guduu_personal.goals import goal_cadence as cadence
from guduu_personal.goals import goal_heartbeat
from guduu_personal.goals import goal_followup
import test_goal_heartbeat as fixture

class Cadence(fixture.Heartbeat):
    def at(self,hour,minute=0,zone='UTC',day='2026-12-03'):
        return datetime.fromisoformat(f'{day}T{hour:02d}:{minute:02d}:00').replace(tzinfo=ZoneInfo(zone)).timestamp()
    def test_all_bands_and_boundary_due(self):
        with fixture.service.database() as c:
            for hour,minutes in [(0,180),(7,180),(8,30),(11,30),(12,60),(13,60),(14,30),(19,30),(20,60),(22,60),(23,180)]:
                self.assertEqual(cadence.policy(fixture.service,c,'one',self.at(hour))['interval_seconds'],minutes*60)
            self.assertEqual(cadence.next_check(fixture.service,c,'one',self.at(7)),self.at(8))
            self.assertEqual(cadence.next_check(fixture.service,c,'one',self.at(11,45)),self.at(12,45))
    def test_local_timezone_and_settings_roundtrip(self):
        settings={**goal_followup.DEFAULT_SETTINGS,'timezone':'America/Los_Angeles','review_periods':[{'start':0,'minutes':180},{'start':8,'minutes':45}]}
        with fixture.service.database() as c:revision=goal_followup.settings(fixture.service,c,'one')['revision']
        response=self.call(dict(action='goal_schedule',revision=revision,settings=settings))
        self.assertEqual(response.status_code,200)
        with fixture.service.database() as c:
            self.assertEqual(goal_followup.settings(fixture.service,c,'one')['review_periods'],settings['review_periods'])
            self.assertEqual(cadence.policy(fixture.service,c,'one',self.at(9,zone=settings['timezone']))['interval_seconds'],2700)
        settings['review_periods']=[{'start':8,'minutes':0}]
        self.assertEqual(self.call(dict(action='goal_schedule',revision='',settings=settings)).status_code,400)
    def test_policy_quiet_flag_follows_owner_quiet_hours(self):
        with patch.object(goal_followup,'settings',return_value={**goal_followup.DEFAULT_SETTINGS,'quiet_start':1,'quiet_end':6}):
            with fixture.service.database() as c:
                self.assertFalse(cadence.policy(fixture.service,c,'one',self.at(23,30))['quiet'])
                self.assertTrue(cadence.policy(fixture.service,c,'one',self.at(4))['quiet'])
    def test_busy_chat_yields_and_resumes(self):
        self.readable=True
        with fixture.service.database() as c:c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one','other-chat','another','pending',self.at(9),'{}'))
        with patch.object(fixture.fixture.tasks,'execute') as execute:
            self.assertEqual(goal_heartbeat.tick(fixture.service,self.at(9)),1);execute.assert_not_called()
        self.assertEqual(self.records()[0]['reason'],'chat_active')
        with fixture.service.database() as c:c.execute("UPDATE turns SET status='succeeded' WHERE id='other-chat'")
        with patch.object(fixture.fixture.tasks,'execute',return_value=None) as execute:
            self.assertEqual(goal_heartbeat.tick(fixture.service,self.at(9,1)),1);execute.assert_called_once()
    def test_orphan_pending_turn_after_crash_does_not_freeze_background(self):
        self.readable=True
        with fixture.service.database() as c:
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one','orphan','another','pending',self.at(9)-cadence.PENDING_ORPHAN_SECONDS-1,'{}'))
            self.assertFalse(cadence.chat_busy(c,'one',self.at(9)))
            self.assertTrue(cadence.chat_busy(c,'one',self.at(9)-60))
        with patch.object(fixture.fixture.tasks,'execute',return_value=None) as execute:
            self.assertEqual(goal_heartbeat.tick(fixture.service,self.at(9)),1);execute.assert_called_once()
        with fixture.service.database() as c:
            # Read-only: the worker never rewrites or replays the orphaned turn.
            self.assertEqual(c.execute("SELECT status FROM turns WHERE id='orphan'").fetchone()[0],'pending')
            c.execute("DELETE FROM turns WHERE id='orphan'")
    def test_other_account_does_not_block(self):
        with fixture.service.database() as c:
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('two','other','another','pending',1,'{}'))
            self.assertFalse(cadence.chat_busy(c,'one'))
    def test_next_check_reads_settings_once_and_matches_minute_scan(self):
        def scan(settings,started):
            interval=lambda at:cadence.interval_seconds(settings,at)
            candidate=started+interval(started);cursor=(int(started)//60+1)*60
            while cursor<candidate:
                if cursor-started>=interval(cursor):return cursor
                cursor+=60
            while candidate-started<interval(candidate):candidate+=60
            return candidate
        for zone in ('UTC','America/Los_Angeles','Asia/Kathmandu'):
            settings={**goal_followup.DEFAULT_SETTINGS,'timezone':zone,'review_periods':cadence.DEFAULT_PERIODS}
            with patch.object(goal_followup,'settings',return_value=settings) as read,fixture.service.database() as c:
                for day in ('2026-03-08','2026-11-01','2026-12-03'):
                    for hour in range(24):
                        for minute in (0,7,59):
                            started=self.at(hour,minute,zone=zone,day=day)+13.5
                            read.reset_mock()
                            self.assertEqual(cadence.next_check(fixture.service,c,'one',started),scan(settings,started))
                            self.assertEqual(read.call_count,1)
    def test_dst_next_check_is_future(self):
        with patch.object(goal_followup,'settings',return_value={**goal_followup.DEFAULT_SETTINGS,'timezone':'America/Los_Angeles'}):
            with fixture.service.database() as c:
                for day in ('2026-03-08','2026-11-01'):
                    now=self.at(1,30,zone='America/Los_Angeles',day=day)
                    due=cadence.next_check(fixture.service,c,'one',now)
                    self.assertGreater(due,now);self.assertLessEqual(due-now,10800)
    def test_background_automation_does_not_claim_during_chat(self):
        from guduu_personal.goals import goal_automation
        with fixture.service.database() as c:
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one','busy','another','pending',self.at(9),'{}'))
            c.execute('INSERT OR REPLACE INTO personal_goal_grants VALUES(?,?,?,?,?)',('one',self.ident,'grant',1,'{}'))
        with patch.object(goal_automation,'claim') as claim:
            self.assertEqual(goal_automation.tick(fixture.service,self.at(9)),0)
            claim.assert_not_called()
        with fixture.service.database() as c:c.execute("DELETE FROM personal_goal_grants WHERE id='grant'")
