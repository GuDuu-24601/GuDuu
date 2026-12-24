# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import json
import unittest
import test_idea_board as fixture
from guduu_personal.goals import goal_execution as execution
from guduu_personal.goals import goal_followup

class Execution(unittest.TestCase):
    setUpBase=fixture.IdeaBoard.setUp
    tearDown=fixture.IdeaBoard.tearDown
    def setUp(self):
        self.setUpBase();execution.install(self.c);goal_followup.install(self.c)
        self.c.execute('CREATE TABLE turns(actor TEXT,id TEXT,thread TEXT,status TEXT,document TEXT)')
        self.c.execute('CREATE TABLE deleted_conversations(actor TEXT,id TEXT)')
        decision=dict(action='create',id='',revision='',title='Write report',evidence='Write report',next_step='',completion_criteria='Report delivered',steps=[dict(title='Draft report',criteria='Draft reviewed',owner='ai',depends_on=[]),dict(title='Deliver',criteria='Delivered',owner='user',depends_on=[0])])
        self.goal=goal_followup.apply(self.app,self.c,'owner','thread','start','Write report',decision,now=100)
        self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','run','thread','pending',self.app.seal('owner','run',{})))
        self.c.commit()
    def row(self):return execution.load_goal(self.app,self.c,'owner',self.goal)
    def bind(self,actor='owner'):
        row,g=self.row()
        return execution.bind(self.app,self.c,actor,'thread','run','Generate report.md',dict(goal=self.goal,revision=row['revision'],step=g['goal']['milestones'][0]['id'],evidence='Generate report.md'),'md')
    def finish(self,status='succeeded',bad=False):
        content='Report';artifact=dict(name='report.md',format='md',content=content,size=len(content),digest=hashlib.sha256(content.encode()).hexdigest())
        if bad:artifact['digest']='wrong'
        self.c.execute('UPDATE turns SET status=?,document=? WHERE actor=? AND id=?',(status,self.app.seal('owner','run',{'generated_file':artifact}),'owner','run'));self.c.commit()
    def review(self):return execution.review(self.app,'owner',dict(action='goal_execution_review',turn='run',revision=self.row()[0]['revision']))
    def test_result_integrity_then_user_review_then_next_step(self):
        self.assertTrue(self.bind());self.finish();self.assertTrue(execution.reconcile(self.app,self.c,'owner','run'))
        self.assertFalse(self.row()[1]['goal']['milestones'][0]['completed'])
        card=execution.inbox(self.app,self.c,'owner')[0];self.assertEqual(card['state'],'awaiting_review')
        result=self.review();self.assertTrue(result['idea']['goal']['milestones'][0]['completed'])
        self.assertEqual(result['idea']['goal']['next_step'],'Deliver');self.assertEqual(result['idea']['goal']['status'],'active')
        self.assertEqual(execution.inbox(self.app,self.c,'owner'),[])
    def test_duplicate_event_and_lost_review_reply_do_not_repeat_updates(self):
        self.bind();self.assertTrue(self.bind());self.finish();execution.tick(self.app)
        old=self.row()[0]['revision'];self.assertEqual(execution.tick(self.app),0);self.assertEqual(old,self.row()[0]['revision'])
        body=dict(action='goal_execution_review',turn='run',revision=old)
        first=execution.review(self.app,'owner',body);second=execution.review(self.app,'owner',body);self.assertEqual(first,second)
    def test_corrupt_artifact_is_not_completion(self):
        self.bind();self.finish(bad=True);execution.tick(self.app)
        self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['reason'],'artifact_unverified')
        with self.assertRaises(self.app.Rejected):self.review()
        self.assertFalse(self.row()[1]['goal']['milestones'][0]['completed'])
    def test_unknown_result_never_replayed(self):
        self.bind();self.finish('uncertain');self.assertEqual(execution.tick(self.app),1)
        self.assertEqual(execution.tick(self.app),0)
        self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['reason'],'execution_uncertain')
    def test_pause_then_resume_reconciles_without_execution(self):
        self.bind();self.finish();row,record=self.row();record['goal']['status']='paused';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        execution.tick(self.app);self.assertEqual(execution.inbox(self.app,self.c,'owner'),[])
        row,record=self.row();record['goal']['status']='active';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        execution.tick(self.app);self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['state'],'awaiting_review')
    def test_changed_step_blocks_old_result(self):
        self.bind();self.finish();row,record=self.row();record['goal']['milestones'][0]['criteria']='Different criterion';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        execution.tick(self.app)
        self.assertEqual(self.c.execute('SELECT state FROM personal_goal_execution').fetchone()[0],'needs_input')
        self.assertFalse(self.row()[1]['goal']['milestones'][0]['completed'])
    def test_foreign_actor_and_deleted_history_cannot_supply_result(self):
        self.assertFalse(self.bind('stranger'));self.bind();self.finish();execution.tick(self.app)
        self.assertEqual(execution.inbox(self.app,self.c,'stranger'),[])
        self.c.execute('INSERT INTO deleted_conversations VALUES(?,?)',('owner','thread'));self.c.commit()
        self.assertEqual(execution.inbox(self.app,self.c,'owner'),[])
        with self.assertRaises(self.app.Rejected):self.review()
    def test_artifact_changed_after_verification_requires_new_review(self):
        self.bind();self.finish();execution.tick(self.app);self.finish(bad=True)
        self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['state'],'needs_input')
        with self.assertRaises(self.app.Rejected):self.review()

    def test_step_change_makes_goal_request_replanning(self):
        self.bind();self.finish();execution.tick(self.app)
        row,record=self.row();record['goal']['milestones'][0]['title']='A different draft';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        execution.tick(self.app)
        self.assertEqual(self.row()[1]['goal']['execution']['reason'],'plan_changed')
        with self.assertRaises(self.app.Rejected):self.review()
    def test_stale_review_cannot_overwrite_new_goal_revision(self):
        self.bind();self.finish();execution.tick(self.app);old=self.row()[0]['revision']
        row,record=self.row();record['goal']['blocker']='Changed elsewhere';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        with self.assertRaises(self.app.Rejected):execution.review(self.app,'owner',dict(action='goal_execution_review',turn='run',revision=old))
        self.assertFalse(self.row()[1]['goal']['milestones'][0]['completed'])

    def test_late_verified_result_recovers_without_dispatch_or_automatic_completion(self):
        self.bind();self.finish('uncertain');execution.tick(self.app)
        self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['state'],'needs_input')
        self.finish();self.assertEqual(execution.tick(self.app),1)
        self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['state'],'awaiting_review')
        self.assertFalse(self.row()[1]['goal']['milestones'][0]['completed'])
        revision=self.row()[0]['revision'];self.assertEqual(execution.tick(self.app),0)
        self.assertEqual(self.row()[0]['revision'],revision)
        self.assertTrue(self.review()['idea']['goal']['milestones'][0]['completed'])

    def test_late_result_does_not_bypass_pause(self):
        self.bind();self.finish('uncertain');execution.tick(self.app)
        row,record=self.row();record['goal']['status']='paused';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        self.finish();execution.tick(self.app)
        self.assertEqual(execution.inbox(self.app,self.c,'owner'),[])
        self.assertEqual(self.c.execute('SELECT state FROM personal_goal_execution').fetchone()[0],'paused')
        row,record=self.row();record['goal']['status']='active';goal_followup.save(self.app,self.c,'owner',record);self.c.commit()
        execution.tick(self.app)
        self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['state'],'awaiting_review')

    def test_same_failure_state_updates_reason_without_duplicate_progress(self):
        self.bind();self.finish('uncertain');execution.tick(self.app)
        self.finish(bad=True);self.assertEqual(execution.tick(self.app),1)
        self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['reason'],'artifact_unverified')
        self.assertEqual(execution.tick(self.app),0)
        self.assertFalse(self.row()[1]['goal']['milestones'][0]['completed'])

    def test_changed_artifact_cannot_become_trusted_on_next_heartbeat(self):
        self.bind();self.finish();execution.tick(self.app)
        content='Changed';item=dict(name='report.md',format='md',content=content,size=len(content),digest=hashlib.sha256(content.encode()).hexdigest())
        self.c.execute('UPDATE turns SET document=? WHERE actor=? AND id=?',(self.app.seal('owner','run',{'generated_file':item}),'owner','run'));self.c.commit()
        self.assertEqual(execution.tick(self.app),1)
        for _ in range(3):
            self.assertEqual(execution.tick(self.app),0)
            self.assertEqual(execution.inbox(self.app,self.c,'owner')[0]['reason'],'artifact_changed')
        with self.assertRaises(self.app.Rejected):self.review()
