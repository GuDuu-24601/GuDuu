# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""End-to-end approved DAG execution with synthetic operation and Matrix transports."""
import json
import unittest
from unittest.mock import patch
from datetime import datetime,timezone
import test_idea_board as fixture
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_notifications as notices
from guduu_personal.goals import goal_operations as ops

class GoalAutomation(unittest.TestCase):
    tearDown=fixture.IdeaBoard.tearDown
    def setUp(self):
        fixture.IdeaBoard.setUp(self);goal_followup.install(self.c);flow.install(self.c)
        self.app.account=lambda c,a:{'enabled':True}
        self.c.execute('CREATE TABLE turns(actor TEXT,id TEXT,thread TEXT,status TEXT,created REAL,document TEXT)')
        self.c.execute('CREATE TABLE deleted_conversations(actor TEXT,id TEXT)')
        self.app.MATRIX='https://matrix.invalid'
        self.binding=patch.object(ops,'binding',return_value='current');self.binding.start();self.addCleanup(self.binding.stop)
        self.pair=patch.object(ops,'private_room',return_value=({'owner':'@owner:test','user_id':'@bot:test','access_token':'fixture'},'pair'));self.pair.start();self.addCleanup(self.pair.stop)
        notices.configure(self.app,'owner',dict(action='goal_delivery',revision='',enabled=True,room='!private:test',language='en'))
        self.now=datetime(2026,11,30,12,tzinfo=timezone.utc).timestamp()
    def create(self,review=False,cloud=False):
        steps=[dict(title='Read mail',criteria='Read result available',owner='ai',depends_on=[],operation={'name':'gmail.read','arguments':{},'acceptance':'review' if review else 'read_ready'}),dict(title='List folder',criteria='Read folder index',owner='ai',depends_on=[0],operation={'name':'dropbox.list','arguments':{'path':''},'acceptance':'read_ready'})]
        if cloud:steps[0]['operation']={'name':'cloud.command','arguments':{'workspace':'a'*32,'command':'pytest -q'},'acceptance':'exit_zero'}
        decision=dict(action='create',id='',revision='',title='Collect project results',evidence='Collect results',next_step='',completion_criteria='All specified checks pass',steps=steps)
        self.goal=goal_followup.apply(self.app,self.c,'owner','thread','turn','Collect results',decision,now=self.now-86400);self.c.commit()
        return self.goal
    def approve(self,finish='all_verified',limit=5):
        row,_=flow.load(self.app,self.c,'owner',self.goal)
        return flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision=row['revision'],enabled=True,max_actions=limit,finish=finish))
    def goal_value(self):return flow.load(self.app,self.c,'owner',self.goal)[1]['goal']
    def run_ready(self,*args,**kwargs):return {'status':'ready','items':[],'partial':False}
    def create_timer(self, following=()):
        step = dict(title='Wait for follow-up', criteria='30 minutes elapsed', owner='ai',
                    depends_on=[], operation=dict(name='runtime.wait', arguments={'seconds':'1800'}, acceptance='elapsed'))
        decision = dict(action='create',id='',revision='',title='Timed follow-up',evidence='Wait',
                        next_step='',completion_criteria='Verified approved steps',steps=[step,*following])
        self.goal = goal_followup.apply(self.app,self.c,'owner','thread','timer-turn','Wait',decision,now=self.now)
        self.c.commit()
        self.approve()

    def test_background_timer_recovers_claim_and_reports_once(self):
        self.create_timer()
        with patch.object(ops,'run',side_effect=AssertionError):
            flow.tick(self.app,self.now)
            checkpoint = self.goal_value()['execution']
            self.assertEqual(checkpoint['wake_at'],self.now+1800)
            self.assertIsNone(flow.claim(self.app,'owner',self.goal,self.now+1799))
            self.assertIsNone(flow.claim(self.app,'other',self.goal,self.now+1800))
            interrupted = flow.claim(self.app,'owner',self.goal,self.now+1800)
            self.assertEqual(interrupted['id'],checkpoint['run'])
            flow.tick(self.app,self.now+1801)
            flow.tick(self.app,self.now+1802)
            flow.tick(self.app,self.now+1803)
        self.assertEqual(self.goal_value()['status'],'completed')
        self.assertEqual(self.c.execute('select count(*) from personal_goal_runs').fetchone()[0],1)
        self.assertEqual(self.c.execute('select count(*) from personal_goal_outbox').fetchone()[0],1)

    def test_due_timer_advances_only_its_dependent_step_before_reporting(self):
        next_step=dict(title='Read index',criteria='Index returned',owner='ai',depends_on=[0],
                       operation=dict(name='github.repositories',arguments={},acceptance='read_ready'))
        self.create_timer([next_step])
        with patch.object(ops,'run',side_effect=self.run_ready) as provider:
            flow.tick(self.app,self.now)
            flow.tick(self.app,self.now+1799)
            provider.assert_not_called()
            self.assertFalse(any(step['completed'] for step in self.goal_value()['milestones']))
            for offset in range(1800,1805):flow.tick(self.app,self.now+offset)
            provider.assert_called_once()
        self.assertEqual(self.goal_value()['status'],'completed')
        self.assertEqual(self.c.execute('select count(*) from personal_goal_runs').fetchone()[0],2)
        self.assertEqual(self.c.execute('select count(*) from personal_goal_outbox').fetchone()[0],1)

    def test_stop_background_timer_before_wake(self):
        self.create_timer()
        flow.tick(self.app,self.now)
        gr,_ = flow.grant(self.app,self.c,'owner',self.goal)
        flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision='',
            enabled=False,max_actions=1,finish='review',expected_grant=gr['id']))
        flow.tick(self.app,self.now+1801)
        self.assertEqual(self.goal_value()['execution']['reason'],'timer_cancelled')
        self.assertFalse(self.goal_value()['milestones'][0]['completed'])
        self.assertEqual(self.c.execute('select state from personal_goal_runs').fetchone()[0],'cancelled')
        self.assertEqual(self.c.execute('select count(*) from personal_goal_outbox').fetchone()[0],0)

    def test_stop_after_timer_claim_wins_over_late_completion(self):
        self.create_timer()
        flow.tick(self.app,self.now)
        work = flow.claim(self.app,'owner',self.goal,self.now+1800)
        flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision='',
            enabled=False,max_actions=1,finish='review',expected_grant=work['grant_id']))
        flow.settle(self.app,work,{'status':'ready'},self.now+1801)
        self.assertEqual(self.goal_value()['execution']['reason'],'timer_cancelled')
        self.assertFalse(self.goal_value()['milestones'][0]['completed'])
        self.assertEqual(self.c.execute('select state from personal_goal_runs').fetchone()[0],'cancelled')

    def test_timer_argument_bounds(self):
        for seconds in ('0','-1','1801','01','1.5',1800):
            self.assertFalse(ops.valid(dict(name='runtime.wait',arguments={'seconds':seconds},acceptance='elapsed')))
        for seconds in ('1','1800'):
            self.assertTrue(ops.valid(dict(name='runtime.wait',arguments={'seconds':seconds},acceptance='elapsed')))

    def test_two_steps_verify_advance_finish_and_queue_one_notification(self):
        self.create();self.approve()
        with patch.object(ops,'run',side_effect=self.run_ready) as run:
            self.assertEqual(flow.tick(self.app,self.now),1)
            self.assertEqual(flow.tick(self.app,self.now+1),1)
            self.assertEqual(flow.tick(self.app,self.now+2),0)
            self.assertEqual(run.call_count,2)
        g=self.goal_value();self.assertEqual(g['status'],'completed');self.assertTrue(all(s['completed'] for s in g['milestones']))
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_outbox').fetchone()[0],1)
        self.assertFalse(flow.projection(self.app,self.c,'owner')['grants'][0]['enabled'])
    def test_review_waits_then_continues_after_explicit_acceptance(self):
        self.create(review=True);self.approve('review')
        with patch.object(ops,'run',side_effect=self.run_ready) as run:
            flow.tick(self.app,self.now);flow.tick(self.app,self.now+10);self.assertEqual(run.call_count,1)
            event=flow.projection(self.app,self.c,'owner')['events'][0]
            self.assertEqual(event['state'],'awaiting_review');self.assertFalse(self.goal_value()['milestones'][0]['completed'])
            flow.review(self.app,'owner',dict(action='goal_automation_review',run=event['id'],revision=event['revision']))
            flow.tick(self.app,self.now+20);self.assertEqual(run.call_count,2)
    def test_cloud_unknown_only_polls_same_job_never_resubmits(self):
        self.create(cloud=True);self.approve()
        def run(app,actor,op,ident,expected,poll=False):
            if not poll:raise TimeoutError()
            return {'status':'ready','job':ident,'exit_code':0,'output':'passed','partial':False}
        with patch.object(ops,'run',side_effect=run) as execute:
            flow.tick(self.app,self.now);flow.tick(self.app,self.now+10);flow.tick(self.app,self.now+100)
            self.assertEqual(execute.call_count,2);self.assertFalse(execute.call_args_list[0].kwargs['poll']);self.assertTrue(execute.call_args_list[1].kwargs['poll'])
        self.assertTrue(self.goal_value()['milestones'][0]['completed'])
    def test_crash_after_connector_claim_never_replays(self):
        self.create();self.approve();flow.claim(self.app,'owner',self.goal,self.now)
        with patch.object(ops,'run') as run:flow.tick(self.app,self.now+100);run.assert_not_called()
        self.assertEqual(flow.projection(self.app,self.c,'owner')['events'][0]['state'],'uncertain')
    def test_uncertain_connector_run_is_left_alone_on_later_cycles(self):
        self.create();self.approve();flow.claim(self.app,'owner',self.goal,self.now)
        with patch.object(ops,'run') as run:
            flow.tick(self.app,self.now+100)
            revision=flow.load(self.app,self.c,'owner',self.goal)[0]['revision']
            outbox=self.c.execute('select count(*) from personal_goal_outbox').fetchone()[0]
            for offset in (300,1000,5000,40000):flow.tick(self.app,self.now+offset)
            run.assert_not_called()
        self.assertEqual(flow.load(self.app,self.c,'owner',self.goal)[0]['revision'],revision)
        self.assertEqual(self.c.execute('select count(*) from personal_goal_outbox').fetchone()[0],outbox)
        self.assertEqual(flow.projection(self.app,self.c,'owner')['events'][0]['state'],'uncertain')
    def test_changed_plan_disables_grant(self):
        self.create();self.approve();row,value=flow.load(self.app,self.c,'owner',self.goal);value['goal']['milestones'][0]['operation']['arguments']={'unsafe':'x'};goal_followup.save(self.app,self.c,'owner',value);self.c.commit()
        with patch.object(ops,'run') as run:flow.tick(self.app,self.now);run.assert_not_called()
        self.assertFalse(flow.projection(self.app,self.c,'owner')['grants'][0]['enabled'])
    def test_pause_during_request_does_not_advance(self):
        self.create();self.approve()
        def run(*a,**kw):
            row,value=flow.load(self.app,self.c,'owner',self.goal);value['goal']['status']='paused';goal_followup.save(self.app,self.c,'owner',value);self.c.commit()
            return self.run_ready()
        with patch.object(ops,'run',side_effect=run):flow.tick(self.app,self.now)
        self.assertFalse(self.goal_value()['milestones'][0]['completed']);self.assertEqual(flow.projection(self.app,self.c,'owner')['events'][0]['state'],'suspended')
    def test_action_limit_requires_input(self):
        self.create();self.approve(limit=1)
        with patch.object(ops,'run',side_effect=self.run_ready) as run:flow.tick(self.app,self.now);flow.tick(self.app,self.now+1);self.assertEqual(run.call_count,1)
        self.assertEqual(self.goal_value()['execution']['reason'],'action_limit')
    def test_partial_read_requires_review_even_with_read_ready(self):
        self.create();self.approve()
        with patch.object(ops,'run',return_value={'status':'ready','items':[],'partial':True}):flow.tick(self.app,self.now)
        self.assertEqual(flow.projection(self.app,self.c,'owner')['events'][0]['state'],'awaiting_review')
    def test_no_confirmation_or_foreign_actor_cannot_run(self):
        self.create()
        with patch.object(ops,'run') as run:self.assertEqual(flow.tick(self.app,self.now),0);run.assert_not_called()
        self.assertEqual(flow.projection(self.app,self.c,'stranger')['events'],[])
    def test_forged_cloud_success_not_accepted(self):
        self.create(cloud=True);self.approve()
        with patch.object(ops,'run',return_value={'status':'ready','job':'wrong','exit_code':0}):flow.tick(self.app,self.now)
        self.assertFalse(self.goal_value()['milestones'][0]['completed'])
    def test_daily_notice_idempotent_and_quiet_hours(self):
        self.create();goal_followup.tick(self.app,self.now);goal_followup.tick(self.app,self.now)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_outbox').fetchone()[0],1)
        with patch.object(notices.httpx,'Client') as client:
            client.return_value.__enter__.return_value.put.return_value.json.return_value={'event_id':'$notice'}
            self.assertEqual(notices.tick(self.app,self.now+11*3600),0)
            self.assertEqual(notices.tick(self.app,self.now),1)
            self.assertEqual(notices.tick(self.app,self.now),0)
            self.assertEqual(client.return_value.__enter__.return_value.put.call_count,1)
    def test_owner_quiet_hours_replace_the_default_window(self):
        goal_followup.handle_settings(self.app,'owner',dict(action='goal_schedule',revision='',settings={**goal_followup.DEFAULT_SETTINGS,'quiet_start':1,'quiet_end':6}))
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','late','review')
        with patch.object(notices.httpx,'Client') as client:
            client.return_value.__enter__.return_value.put.return_value.json.return_value={'event_id':'$notice'}
            self.assertEqual(notices.tick(self.app,self.now+16*3600),0)  # 04:00, owner's quiet hours
            self.assertEqual(notices.tick(self.app,self.now+11.5*3600),1)  # 23:30, outside them
    def test_lost_notification_ack_retries_identical_matrix_transaction(self):
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','test','review')
        with patch.object(notices.httpx,'Client') as client:
            http=client.return_value.__enter__.return_value
            http.put.side_effect=[TimeoutError(),None]
            self.assertEqual(notices.tick(self.app,self.now),0)
            http.put.side_effect=None;http.put.return_value.json.return_value={'event_id':'$notice'}
            self.assertEqual(notices.tick(self.app,self.now),0)
            self.assertEqual(http.put.call_count,1)
            self.assertEqual(notices.tick(self.app,self.now+60),1)
            self.assertEqual(http.put.call_args_list[0],http.put.call_args_list[1])
    def test_changed_membership_prevents_push(self):
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','test','review')
        with patch.object(ops,'private_room',return_value=({'owner':'@owner:test'},'changed')),patch.object(notices.httpx,'Client') as http:
            self.assertEqual(notices.tick(self.app,self.now),0);http.assert_not_called()
    def test_disabled_delivery_cancels_queued_notification(self):
        with self.app.database() as c:notices.enqueue(self.app,c,'owner','test','review');config=notices.settings(self.app,c,'owner')
        notices.configure(self.app,'owner',dict(action='goal_delivery',revision=config['revision'],enabled=False,room='',language='en'))
        with patch.object(notices.httpx,'Client') as http:self.assertEqual(notices.tick(self.app,self.now),0);http.assert_not_called()

    def test_resume_after_inflight_pause_uses_saved_connector_result_without_replay(self):
        self.create();self.approve();work=flow.claim(self.app,'owner',self.goal,self.now)
        _,record=flow.load(self.app,self.c,'owner',self.goal);record['goal']['status']='paused';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        flow.settle(self.app,work,{'status':'ready','items':[]},self.now)
        _,record=flow.load(self.app,self.c,'owner',self.goal);record['goal']['status']='active';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        with patch.object(ops,'run') as execute:flow.tick(self.app,self.now+1);execute.assert_not_called()
        self.assertEqual(flow.projection(self.app,self.c,'owner')['events'][0]['state'],'awaiting_review')
    def test_receipt_body_requires_current_capability_access(self):
        self.create();self.approve()
        with patch.object(ops,'run',side_effect=self.run_ready):flow.tick(self.app,self.now)
        event=flow.projection(self.app,self.c,'owner')['events'][0]
        self.assertNotIn('result',event)
        self.assertEqual(flow.result(self.app,'owner',dict(action='goal_automation_result',run=event['id']))['goal_result']['result']['status'],'ready')
        with patch.object(ops,'binding',return_value='different'):
            with self.assertRaises(self.app.Rejected):flow.result(self.app,'owner',dict(action='goal_automation_result',run=event['id']))

    def test_review_finish_waits_for_goal_outcome(self):
        self.create();self.approve('review')
        with patch.object(ops,'run',side_effect=self.run_ready):
            for n in range(3):flow.tick(self.app,self.now+n)
        self.assertEqual(self.goal_value()['status'],'active')
        self.assertEqual(self.goal_value()['execution']['reason'],'confirm_goal_outcome')
    def test_reopened_step_stops_without_replaying(self):
        self.create();self.approve()
        with patch.object(ops,'run',side_effect=self.run_ready) as execute:
            flow.tick(self.app,self.now)
            _,record=flow.load(self.app,self.c,'owner',self.goal);record['goal']['milestones'][0]['completed']=False
            goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
            flow.tick(self.app,self.now+1);self.assertEqual(execute.call_count,1)
        self.assertEqual(self.goal_value()['execution']['reason'],'step_reopened')
    def test_paused_goal_cancels_queued_alert(self):
        self.create(review=True);self.approve('review')
        with patch.object(ops,'run',side_effect=self.run_ready):flow.tick(self.app,self.now)
        _,record=flow.load(self.app,self.c,'owner',self.goal);record['goal']['status']='paused'
        goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        with patch.object(notices.httpx,'Client') as http:
            self.assertEqual(notices.tick(self.app,self.now),0);http.assert_not_called()
        self.assertEqual(self.c.execute('SELECT state FROM personal_goal_outbox').fetchone()[0],'cancelled')
    def test_disable_during_cloud_dispatch_preserves_receipt_identity(self):
        self.create(cloud=True);self.approve();work=flow.claim(self.app,'owner',self.goal,self.now)
        row,_=flow.load(self.app,self.c,'owner',self.goal)
        flow.approve(self.app,'owner',dict(action='goal_automation',goal=self.goal,revision=row['revision'],enabled=False,max_actions=5,finish='all_verified'))
        flow.settle(self.app,work,{'status':'pending'},self.now)
        self.assertEqual(flow.projection(self.app,self.c,'owner')['events'][0]['state'],'suspended')
        self.approve()
        with patch.object(ops,'run',return_value={'status':'pending'}) as execute:
            flow.tick(self.app,self.now+100)
            self.assertTrue(execute.call_args.kwargs['poll']);self.assertEqual(execute.call_args.args[3],work['id'])

    def test_deleted_goal_does_not_expose_orphan_receipt(self):
        self.create();self.approve()
        with patch.object(ops,'run',side_effect=self.run_ready):flow.tick(self.app,self.now)
        event=flow.projection(self.app,self.c,'owner')['events'][0]
        self.c.execute('DELETE FROM personal_ideas WHERE actor=? AND id=?',('owner',self.goal));self.c.commit()
        with self.assertRaises(self.app.Rejected):flow.result(self.app,'owner',dict(action='goal_automation_result',run=event['id']))

    def test_failed_delivery_batch_does_not_starve_later_reminders(self):
        with self.app.database() as c:
            for n in range(21):notices.enqueue(self.app,c,'owner','batch-'+str(n),'review')
            last=c.execute('SELECT id FROM personal_goal_outbox ORDER BY created DESC LIMIT 1').fetchone()[0]
        with patch.object(notices.httpx,'Client') as client:
            http=client.return_value.__enter__.return_value;http.put.side_effect=TimeoutError()
            self.assertEqual(notices.tick(self.app,self.now),0);self.assertEqual(http.put.call_count,20)
            http.put.side_effect=None;http.put.return_value.json.return_value={'event_id':'$notice'}
            notices.tick(self.app,self.now+1)
            self.assertTrue(http.put.call_args_list[20].args[0].endswith(last))

    def test_release_blocks_saved_goal_without_manual_prompt_or_notice(self):
        from guduu_personal.catalog import launch_policy
        from guduu_personal.goals import goal_heartbeat
        self.create()
        self.approve()
        before = self.goal_value()['milestones']
        prior_execution = self.goal_value().get('execution')
        notices.enqueue(self.app,self.c,'owner','old-input','input',goal=self.goal)
        self.c.commit()
        queued = self.c.execute('SELECT document FROM personal_goal_outbox').fetchone()
        ident = self.c.execute('SELECT id FROM personal_goal_outbox').fetchone()[0]
        value = self.app.unseal('owner','goal-notice:'+ident,queued[0])
        with launch_policy.using('personal-v1'), patch.object(ops,'run') as run:
            self.assertIsNone(flow.claim(self.app,'owner',self.goal,self.now))
            run.assert_not_called()
            goal = self.goal_value()
            self.assertEqual(goal.get('execution'), prior_execution)
            self.assertEqual(goal['milestones'], before)
            from guduu_personal.goals import idea_board
            projected = idea_board.projection({'goal':goal})['goal']
            self.assertEqual((projected['blocker'],projected['next_step']), ('CAPABILITY_NOT_RELEASED',''))
            self.assertEqual(projected['milestones'], before)
            self.assertEqual(projected['execution'], {'state':'blocked','reason':'capability_not_released'})

            self.assertEqual(goal_heartbeat.classify(self.app,self.c,'owner',{**goal,'_idea':self.goal}), ('blocked','capability_not_released'))
            context = goal_followup.context(self.app,self.c,'owner','thread')[0]
            self.assertEqual((context['blocker'],context['next_step']), ('CAPABILITY_NOT_RELEASED',''))
            self.assertEqual(goal_followup.review_actor(self.app,self.c,'owner',self.now), 0)
            self.assertEqual(notices.eligible(self.app,self.c,'owner',value,self.now), 'cancelled')
            with patch.object(notices.httpx,'Client') as client:
                self.assertEqual(notices.tick(self.app,self.now), 0)
                client.assert_not_called()
            self.assertEqual(self.c.execute('SELECT state FROM personal_goal_outbox').fetchone()[0], 'cancelled')

            notices.enqueue(self.app,self.c,'owner','new-input','input',goal=self.goal)
            self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_outbox').fetchone()[0], 1)
        self.assertEqual(flow.grant(self.app,self.c,'owner',self.goal)[0]['enabled'], 1)

    def test_core_timer_still_runs_and_completed_external_steps_do_not_block(self):
        from guduu_personal.catalog import launch_policy
        with launch_policy.using('personal-v1'):
            self.create_timer()
            flow.tick(self.app,self.now)
            self.assertEqual(self.goal_value()['execution']['reason'], 'waiting_timer')
            flow.tick(self.app,self.now+1801)
            flow.tick(self.app,self.now+1802)
            self.assertEqual(self.goal_value()['status'], 'completed')
            self.assertFalse(launch_policy.goal_blocked({'status':'active','milestones':[
                {'completed':True,'operation':{'name':'gmail.read'}}]}))
