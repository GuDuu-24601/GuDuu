# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Admission explanations preserve existing authorization and task data."""
import time
import unittest
from unittest.mock import patch
from guduu_personal.execution import send_readiness
import test_sessions as fixture

class Readiness(unittest.TestCase):
    def project(self, **changes):
        args=dict(can_send=False, enabled=True, compatible=True, configured=True,
                  memory_limited=False, allowed=False, daily_limited=False,
                  free_service_limited=False, active=[], turns=[], now=86401)
        return send_readiness.project(**(args | changes))

    def test_daily_reset_and_allowance_are_distinct(self):
        daily=self.project(daily_limited=True)
        self.assertEqual(daily['reset_at'],172800)
        self.assertEqual(daily['reason'],'daily_turn_limit')
        self.assertFalse(daily['automatic_retry'])
        self.assertIsNone(self.project()['reset_at'])
        self.assertEqual(self.project()['reason'],'allowance_unavailable')

    def test_original_task_takes_priority_over_new_send(self):
        for status, expected in [('privacy_paused','privacy_review_required'),('budget_paused','task_budget_paused')]:
            self.assertEqual(self.project(daily_limited=True,turns=[{'status':status}])['reason'],expected)
        self.assertEqual(self.project(daily_limited=True,active=[{'id':'existing'}])['reason'],'task_running')

    def test_rollover_and_ready_do_not_offer_auto_send(self):
        self.assertEqual(self.project(daily_limited=True,now=172800)['reset_at'],259200)
        self.assertEqual(self.project(can_send=True)['reason'],'ready')
        self.assertFalse(self.project(can_send=True)['automatic_retry'])

class ReadinessAPI(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    post=fixture.Sessions.post
    def setUp(self):fixture.Sessions.setUp(self)

    def test_daily_denial_preserves_account_turns_and_other_owner(self):
        service=fixture.service
        first=self.state()
        with service.database() as c:
            a=service.account(c,'one');a['count']=50;a['day']=time.strftime('%Y-%m-%d',time.gmtime())
            service.save(c,'one',a)
        with patch.object(service,'WEEKLY_USAGE',False), patch.object(service.stripe_billing,'enabled',return_value=False), patch.object(service.free_allowance,'projection',return_value=None), patch.object(service.natural_memory,'enabled',return_value=False), patch.object(service,'generate') as generate:
            state=self.state()
            self.assertFalse(state['can_send'])
            self.assertEqual(state['send_readiness']['reason'],'daily_turn_limit')
            self.assertEqual(next(v for v in state['capability_catalog']['items'] if v['id']=='usage')['send_readiness'],state['send_readiness'])
            result=self.post('send',state,id='a'*32,thread=state['thread'],text='Keep this draft',consent=True)
            self.assertEqual(result.status_code,409)
            self.assertEqual(self.state()['turns'],state['turns'])
            self.assertEqual(self.state()['revision'],state['revision'])
            self.assertEqual(self.state('two')['send_readiness']['reason'],'ready')
            generate.assert_not_called()
            with service.database() as c:
                a=service.account(c,'one');a['day']='2000-01-01';service.save(c,'one',a)
            self.assertTrue(self.state()['can_send'])
            self.assertEqual(self.state()['send_readiness']['reason'],'ready')
            generate.assert_not_called()



class BillingParity(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state
    post = fixture.Sessions.post

