# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline approval, recovery, and delivery through the persisted goal executor."""
import json
import unittest
from unittest.mock import patch

import test_goal_automation as fixture
from guduu_personal.goals import goal_automation as flow, goal_operations as ops
from guduu_personal.goals import goal_followup, goal_notifications as notices


class Delivery(unittest.TestCase):
    setUp = fixture.GoalAutomation.setUp
    tearDown = fixture.GoalAutomation.tearDown
    create = fixture.GoalAutomation.create
    approve = fixture.GoalAutomation.approve
    goal_value = fixture.GoalAutomation.goal_value

    def start(self, count=2):
        self.create()
        self.approve()
        self.provider = patch.object(ops, 'run', return_value=self.ready('private body')).start()
        self.addCleanup(patch.stopall)
        for i in range(count):
            flow.tick(self.app, self.now+i)

    @staticmethod
    def ready(value):
        return dict(status='ready',items=[value],partial=False)

    def first_id(self):
        return self.goal_value()['milestones'][0]['completion_evidence']['run']

    def notice(self):
        row = self.c.execute('SELECT * FROM personal_goal_outbox').fetchone()
        data = self.app.unseal('owner','goal-notice:'+row['id'],row['document'])
        return notices.eligible(self.app,self.c,'owner',data,self.now+10)

    def test_verified_delivery_and_deleted_source(self):
        self.start()
        for i in range(2,6):
            flow.tick(self.app,self.now+i)
        goal = self.goal_value()
        self.assertEqual(goal['status'],'completed')
        manifest = goal['completion_evidence']
        self.assertEqual(manifest['plan'],flow.fingerprint(goal))
        self.assertEqual([s['step'] for s in manifest['steps']],[s['id'] for s in goal['milestones']])
        self.assertNotIn('private body',json.dumps(manifest))
        self.assertEqual(self.provider.call_count,2)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_outbox').fetchone()[0],1)
        self.assertEqual(self.notice(),'ready')
        body = dict(action='goal_automation_result',run=self.first_id())
        self.assertTrue(flow.result(self.app,'owner',body)['goal_result']['untrusted_source'])
        self.c.execute("INSERT INTO deleted_conversations VALUES('owner','thread')")
        self.c.commit()
        self.assertEqual(self.notice(),'cancelled')
        with self.assertRaises(self.app.Rejected):
            flow.result(self.app,'owner',body)

    def test_lost_dependency_stops_even_without_input_mapping(self):
        self.start(1)
        self.c.execute('DELETE FROM personal_goal_runs')
        self.c.commit()
        flow.tick(self.app,self.now+2)
        self.assertEqual(self.provider.call_count,1)
        self.assertEqual(self.goal_value()['execution']['reason'],'INPUT_RESULT_UNAVAILABLE')

    def test_changed_result_stops_delivery_and_readback(self):
        self.start()
        ident = self.first_id()
        doc = self.c.execute('SELECT document FROM personal_goal_runs WHERE id=?',(ident,)).fetchone()[0]
        data = self.app.unseal('owner','goal-run:'+ident,doc)
        data['result'] = self.ready('replacement')
        self.c.execute('UPDATE personal_goal_runs SET document=? WHERE id=?',
                       (self.app.seal('owner','goal-run:'+ident,data),ident))
        self.c.commit()
        for i in range(2,6):
            flow.tick(self.app,self.now+i)
        self.assertEqual(self.goal_value()['execution']['reason'],'INPUT_RESULT_CHANGED')
        self.assertEqual(self.goal_value()['status'],'active')
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_outbox').fetchone()[0],1)
        with self.assertRaises(self.app.Rejected):
            flow.result(self.app,'owner',dict(action='goal_automation_result',run=ident))

    def test_permission_restored_without_replay(self):
        self.start()
        with patch.object(ops,'binding',return_value='different'):
            flow.tick(self.app,self.now+2)
        self.assertEqual(self.goal_value()['execution']['reason'],'INPUT_PERMISSION_CHANGED')
        flow.tick(self.app,self.now+3)
        self.assertEqual(self.goal_value()['status'],'completed')
        self.assertEqual(self.provider.call_count,2)

    def test_interrupted_read_ignores_late_attempt_and_resumes(self):
        self.start(0)
        def claim(delta):
            return flow.claim(self.app,'owner',self.goal,self.now+delta)
        old = claim(0)
        self.assertIsNone(claim(100))
        self.assertIsNone(claim(200))
        self.provider.assert_not_called()
        row,_ = flow.load(self.app,self.c,'owner',self.goal)
        flow.retry_read(self.app,'owner',dict(action='goal_automation_retry',run=old['id'],
                                              revision=row['revision'],consent=True))
        fresh = claim(201)
        self.assertEqual(old['id'],fresh['id'])
        self.assertNotEqual(old['data']['attempt'],fresh['data']['attempt'])
        self.assertEqual(flow.dispatch(self.app,old)['status'],'unavailable')
        flow.settle(self.app,old,self.ready('stale'),self.now+202)
        self.assertFalse(self.goal_value()['milestones'][0]['completed'])
        flow.settle(self.app,fresh,flow.dispatch(self.app,fresh),self.now+203)
        for i in (204,205):
            flow.tick(self.app,self.now+i)
        self.assertEqual(self.goal_value()['status'],'completed')
        self.assertEqual(self.provider.call_count,2)

    def test_cloud_workspace_paused_after_success_blocks_dependent_step(self):
        from guduu_personal.goals import task_lifecycle
        task_lifecycle.install(self.c)
        workspace = dict(id='a'*32,room='room',commit='version')
        self.app.account = lambda c,a: dict(enabled=True,coding_workspaces=[workspace])
        binding = json.dumps(dict(workspace=workspace['id'],room='room',commit='version',epoch='one'))
        with patch.object(ops,'binding',return_value=binding):
            self.create(cloud=True)
            self.approve()
            work = flow.claim(self.app,'owner',self.goal,self.now)
            flow.settle(self.app,work,dict(status='ready',job=work['id'],exit_code=0),self.now)
            workspace['paused_at_event']='paused'
            self.assertIsNone(flow.claim(self.app,'owner',self.goal,self.now+1))
            self.assertEqual(self.goal_value()['execution']['reason'],'INPUT_PERMISSION_CHANGED')
            workspace.pop('paused_at_event')
            self.assertIsNotNone(flow.claim(self.app,'owner',self.goal,self.now+2))

    def test_ambiguous_dependency_rejected_at_intake(self):
        step = dict(title='Check',criteria='confirmed',owner='user',depends_on=[])
        decision = dict(action='create',id='',revision='',title='Report',evidence='Report',
                        next_step='',completion_criteria='All checked',
                        steps=[step,step,dict(step,depends_on=[0,0])])
        self.assertFalse(goal_followup.valid(decision))
        decision['steps'][-1]['depends_on']=[0,1]
        self.assertTrue(goal_followup.valid(decision))


class FileDelivery(unittest.TestCase):
    def test_reviewed_artifact_must_still_match_at_handoff(self):
        import test_goal_execution as files
        from guduu_personal.goals import goal_execution
        case = files.Execution()
        case.setUp()
        self.addCleanup(case.tearDown)
        self.assertTrue(case.bind())
        case.finish()
        goal_execution.tick(case.app)
        case.review()
        goal = case.row()[1]['goal']
        def handoff():
            return flow.guard.verify(case.app, case.c, 'owner', case.goal, goal, 'grant', {},
                                     [goal['milestones'][0]['id']])
        self.assertEqual(handoff()[0]['source'],'user_result_review')
        case.finish(bad=True)
        with self.assertRaisesRegex(ValueError,'INPUT_RESULT_CHANGED'):
            handoff()
        case.finish()
        case.c.execute("INSERT INTO deleted_conversations VALUES('owner','thread')")
        with self.assertRaisesRegex(ValueError,'INPUT_RESULT_UNAVAILABLE'):
            handoff()
