# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Half-hour scheduling, continuation and privacy using isolated provider fixtures."""
import unittest
from unittest.mock import patch
import test_connection_tasks as fixture
from guduu_personal.goals import goal_heartbeat as heartbeat
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_automation
service=fixture.service

class Heartbeat(unittest.TestCase):
    call=fixture.ConnectionTasks.call
    def setUp(self):
        fixture.ConnectionTasks.setUp(self)
        with service.database() as c:
            c.execute('DELETE FROM personal_goal_heartbeats')
            c.execute('DELETE FROM personal_goal_worker')
            c.execute('DELETE FROM personal_goal_settings')
            c.execute("UPDATE turns SET status='succeeded' WHERE id=?",(self.turn,))
    def goal(self, **changes):
        with service.database() as c:
            _,record=goal_automation.load(service,c,'one',self.ident)
            record['goal'].update(changes)
            goal_followup.save(service,c,'one',record)
    def records(self):
        with service.database() as c:return heartbeat.history(c,'one',self.ident)['items']
    def test_due_survives_new_invocations_and_records_every_check(self):
        self.assertEqual(heartbeat.tick(service,100),1)
        self.assertEqual(heartbeat.tick(service,1899),0)
        self.assertEqual(heartbeat.tick(service,10900),1)
        self.assertEqual([r['state'] for r in self.records()],['needs_input','needs_input'])
    def test_authorized_read_and_summary_continue_once(self):
        self.readable=True
        with patch.object(fixture.tasks.google_connection,'gmail_read',return_value={'status':'ready','items':[],'partial':False}) as read:
            self.assertEqual(heartbeat.tick(service,100),1)
            self.assertEqual(heartbeat.tick(service,1900),0)
            self.assertEqual(read.call_count,1)
        self.assertEqual(self.records()[0]['state'],'completed')
    def test_paused_and_completed_are_excluded(self):
        for state in ('paused','completed'):
            self.goal(status=state)
            with patch.object(fixture.tasks,'execute') as execute:
                self.assertEqual(heartbeat.tick(service,100),0)
                execute.assert_not_called()
        self.assertEqual(self.records(),[])
    def test_uncertain_summary_never_replayed(self):
        self.readable=True
        with service.database() as c:
            _,v=goal_automation.load(service,c,'one',self.ident)
            v['goal']['connection_task']['state']='summary_unconfirmed'
            goal_followup.save(service,c,'one',v)
        with patch.object(fixture.tasks,'summarize') as summarize:
            heartbeat.tick(service,100);heartbeat.tick(service,1900)
            summarize.assert_not_called()
        self.assertEqual(self.records()[0]['reason'],'recovery_required')
    def test_unknown_original_turn_does_not_trigger_model(self):
        self.readable=True
        with service.database() as c:c.execute("UPDATE turns SET status='uncertain' WHERE id=?",(self.turn,))
        with patch.object(fixture.tasks,'execute') as execute:
            heartbeat.tick(service,100);execute.assert_not_called()
    def test_interrupted_claim_is_retained_and_not_replayed_early(self):
        with service.database() as c:c.execute('INSERT INTO personal_goal_heartbeats VALUES(?,?,?,?,?,?,?)',('one',self.ident,'interrupted',100,None,'running',''))
        self.assertEqual(heartbeat.tick(service,1899),0)
        heartbeat.tick(service,10900)
        self.assertEqual(self.records()[1]['state'],'interrupted')
    def test_history_pagination_and_actor_isolation(self):
        for i in range(55):heartbeat.tick(service,100+i*10800)
        with service.database() as c:
            first=heartbeat.history(c,'one',self.ident)
            second=heartbeat.history(c,'one',self.ident,first['next_before'])
            self.assertEqual(len(first['items']),50);self.assertEqual(len(second['items']),5)
            self.assertEqual(heartbeat.history(c,'two',self.ident)['items'],[])
        response=self.call(dict(action='goal_heartbeat_history',revision='',goal=self.ident,before=None),actor='two')
        self.assertEqual(response.status_code,404)
    def test_failed_check_record_is_safe_and_no_secret_error(self):
        self.readable=True
        with patch.object(fixture.tasks,'execute',side_effect=RuntimeError('SECRET provider response')):heartbeat.tick(service,100)
        self.assertEqual(self.records()[0]['reason'],'check_failed')
        self.assertNotIn('SECRET',str(self.records()))
    def test_worker_health_controls_avatar_state(self):
        heartbeat.tick(service,100)
        with service.database() as c:
            self.assertEqual(heartbeat.projection(service,c,'one',101)['state'],'unavailable')
        heartbeat.goal_worker_health.record(service,{'heartbeat':'ok'},100,100)
        with service.database() as c:
            self.assertEqual(heartbeat.projection(service,c,'one',101)['state'],'scheduled')
            self.assertEqual(heartbeat.projection(service,c,'one',401)['state'],'unavailable')

    def test_concurrent_checks_claim_once(self):
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:heartbeat.tick(service,100),range(2)))
        self.assertEqual(sum(results),1)
        self.assertEqual(len(self.records()),1)
    def test_account_disabled_prevents_continuation(self):
        self.readable=True
        with service.database() as c:
            account=service.account(c,'one');account['enabled']=False;service.save(c,'one',account)
        with patch.object(fixture.tasks,'execute') as execute:
            self.assertEqual(heartbeat.tick(service,100),0);execute.assert_not_called()
    def test_successful_owner_history_endpoint(self):
        heartbeat.tick(service,100)
        response=self.call(dict(action='goal_heartbeat_history',revision='',goal=self.ident,before=None))
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(response.get_json()['goal_heartbeat_history']['items']),1)

    def test_release_pauses_legacy_connector_task_before_read_or_summary(self):
        from guduu_personal.catalog import launch_policy
        self.readable = True
        with launch_policy.using('personal-v1'), patch.object(fixture.tasks,'execute') as execute, patch.object(fixture.tasks,'summarize') as summarize:
            heartbeat.tick(service,100)
            execute.assert_not_called()
            summarize.assert_not_called()
            self.assertEqual((self.records()[0]['state'],self.records()[0]['reason']), ('blocked','capability_not_released'))
            with service.database() as c:
                self.assertEqual(heartbeat.projection(service,c,'one',101)['needs_input'], [])
