# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
import test_goal_automation as fixture
from guduu_personal.goals import goal_followup as goals
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_operations as ops

class Replan(unittest.TestCase):
    setUp=fixture.GoalAutomation.setUp
    tearDown=fixture.GoalAutomation.tearDown
    create=fixture.GoalAutomation.create
    approve=fixture.GoalAutomation.approve
    goal_value=fixture.GoalAutomation.goal_value
    run_ready=fixture.GoalAutomation.run_ready
    def replan(self):
        row,value=flow.load(self.app,self.c,'owner',self.goal)
        d=dict(action='replan',id=self.goal,revision=row['revision'],title=value['goal']['title'],evidence='Change the remaining plan',next_step='',completion_criteria='Revised result verified',steps=[dict(title='Read repository inventory',criteria='Inventory ready',owner='ai',depends_on=[],operation=dict(name='github.repositories',arguments={},acceptance='review'))])
        with self.app.database() as c:return goals.apply(self.app,c,'owner','thread','revision-turn',d['evidence'],d,now=self.now+10)
    def test_redirect_waiting_timer_preserves_history_and_cancels_old_wake(self):
        fixture.GoalAutomation.create_timer(self)
        flow.tick(self.app,self.now)
        old_run=self.goal_value()['execution']['run']
        elapsed=flow.claim(self.app,'owner',self.goal,self.now+1800)
        self.assertEqual(self.replan(),self.goal)
        flow.settle(self.app,elapsed,{'status':'ready'},self.now+1801)
        with patch.object(ops,'run') as external:
            flow.tick(self.app,self.now+1801)
            external.assert_not_called()
        self.assertEqual(self.c.execute('select state from personal_goal_runs where id=?',(old_run,)).fetchone()[0],'cancelled')
        self.assertEqual(self.goal_value()['execution']['reason'],'review_replanned_operations')
        self.assertEqual(self.goal_value()['plan_version'],2)
        self.assertEqual(self.c.execute('select count(*) from personal_goal_outbox').fetchone()[0],0)

    def test_replan_preserves_completed_evidence_and_revokes_old_grant(self):
        self.create();self.approve()
        with patch.object(ops,'run',side_effect=self.run_ready):flow.tick(self.app,self.now)
        completed=self.goal_value()['milestones'][0]
        self.assertEqual(self.replan(),self.goal)
        result=self.goal_value();self.assertEqual(result['milestones'][0],completed)
        self.assertEqual(result['milestones'][1]['depends_on'],[completed['id']])
        change, = result['plan_history']
        self.assertEqual((change['from_version'],change['to_version'],result['plan_version']),(1,2,2))
        self.assertEqual(change['added_steps'],result['milestones'][1:])
        self.assertNotIn(completed['id'],change['removed_step_ids'])
        self.assertEqual(change['reason'],'Change the remaining plan')
        with patch.object(ops,'run') as run:flow.tick(self.app,self.now+20);run.assert_not_called()
        self.approve('review')
        with patch.object(ops,'run',side_effect=self.run_ready) as run:flow.tick(self.app,self.now+30);self.assertEqual(run.call_count,1)
    def test_two_source_report_does_not_schedule_a_third_provider_read(self):
        from guduu_personal.goals import goal_planning
        def read(name, arguments):
            return dict(title='Read source', criteria='Results available', owner='ai', depends_on=[],
                        operation=dict(name=name, arguments=arguments, acceptance='read_ready'))
        reads = [read('notion.search', {'query':'test'}), read('dropbox.list', {'path':''})]
        final = dict(reads[0], depends_on=[0, 1], title='Compare results and report')
        goal = dict(action='draft', id='', revision='', title='Compare sources', evidence='test',
                    next_step='', completion_criteria='Deliver the report', steps=[*reads, final])
        with patch('guduu_personal.context.conversation_judgment.choose', return_value={'goal':goal}):
            self.assertEqual(goal_planning.plan({}, 'test', [], [], [])['goal']['steps'], reads)
        final['title'] = 'Read Notion again'
        self.assertIs(goal_planning.reviewed_read_steps(goal), goal)

    def test_named_manual_revision_saves_version_without_replaying_success(self):
        from guduu_personal.goals import goal_planning
        self.create(); self.approve()
        with patch.object(ops, 'run', side_effect=self.run_ready):
            flow.tick(self.app, self.now)
        with patch.object(ops, 'run', return_value={'status':'failed', 'reason':'folder_not_found'}) as run:
            self.assertEqual(flow.tick(self.app, self.now + 1), 1)
            run.assert_called_once()
        self.assertEqual(self.goal_value()['execution']['state'], 'waiting_input')
        context = goals.context(self.app, self.c, 'owner', 'thread')
        text = ('Replan this goal, Collect project results. The folder listing failed. '
                'Replace only the unfinished step with a manual step for me to check the folder path. '
                'Save the revised plan for review.')
        with patch('guduu_personal.context.conversation_judgment.choose', side_effect=AssertionError):
            proposal = goal_planning.plan({}, text, [], context, [])['goal']
        before = self.goal_value()['milestones'][0]
        self.assertIsNone(goal_planning.manual_revision(text, context * 2))
        with self.app.database() as c:
            self.assertEqual(goals.apply(self.app,c,'owner','thread','revision-test',text,proposal), self.goal)
        after = self.goal_value()
        self.assertEqual((after['plan_version'], after['milestones'][0]), (2, before))
        self.assertEqual(after['milestones'][1]['owner'], 'user')
        self.assertNotIn('operation', after['milestones'][1])
        with patch.object(ops, 'run') as run:
            flow.tick(self.app, self.now + 10)
            run.assert_not_called()

    def test_stop_after_worker_advance_cannot_disable_replacement_grant(self):
        self.create()
        revision = flow.load(self.app,self.c,'owner',self.goal)[0]['revision']
        self.approve()
        first = flow.grant(self.app,self.c,'owner',self.goal)[0]['id']
        with patch.object(ops,'run',side_effect=self.run_ready):
            flow.tick(self.app,self.now)
        stop = dict(action='goal_automation',goal=self.goal,revision=revision,enabled=False,
                    max_actions=1,finish='review')
        flow.approve(self.app,'owner',stop)
        self.assertFalse(flow.grant(self.app,self.c,'owner',self.goal)[0]['enabled'])
        self.approve()
        with self.assertRaises(self.app.Rejected):
            flow.approve(self.app,'owner',dict(stop,expected_grant=first))
        current = flow.grant(self.app,self.c,'owner',self.goal)[0]
        self.assertTrue(current['enabled'])
        flow.approve(self.app,'owner',dict(stop,expected_grant=current['id']))
        self.assertFalse(flow.grant(self.app,self.c,'owner',self.goal)[0]['enabled'])

    def test_unconfirmed_or_paused_work_cannot_be_replaced(self):
        self.create();self.approve();flow.claim(self.app,'owner',self.goal,self.now)
        self.assertIsNone(self.replan())
