# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real overlap, serial write barriers and durable background identity boundaries."""
import contextvars
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from guduu_personal.goals import goal_parallel as parallel
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_operations as ops
from test_goal_automation import GoalAutomation


def work(index, operation='gmail.read', actor='owner', goal=None):
    return {'id':str(index),'actor':actor,'goal':goal or str(index),'poll':False,
            'data':{'operation':{'name':operation}}}


class Scheduler(unittest.TestCase):
    def test_independent_reads_overlap_but_settle_in_order(self):
        barrier=threading.Barrier(2);settled=[];context=contextvars.ContextVar('scope');context.set('owner')
        def dispatch(w):
            self.assertEqual(context.get(),'owner');barrier.wait(timeout=2);return w['id']
        self.assertEqual(parallel.execute([work(1),work(2,'notion.search')],dispatch,lambda w,r:settled.append(r)),2)
        self.assertEqual(settled,['1','2'])

    def test_credentials_and_goal_conflicts_never_overlap(self):
        for works in ([work(1),work(2,'google.youtube')], [work(1),work(2,'drive.list')]):
            events=[]
            parallel.execute(works,lambda w:events.append('run'+w['id']),lambda w,r:events.append('settle'+w['id']))
            self.assertEqual(events,['run1','settle1','run2','settle2'])

    def test_independent_steps_in_same_goal_overlap(self):
        barrier=threading.Barrier(2);seen=[]
        def dispatch(w):barrier.wait(timeout=2);return w['id']
        parallel.execute([work(1,goal='same'),work(2,'notion.search',goal='same')],dispatch,lambda w,r:seen.append(r))
        self.assertEqual(seen,['1','2'])

    def test_writes_and_unknown_operations_are_serial_barriers(self):
        for name in ('cloud.command','not_registered','cloud.observe'):
            events=[]
            def dispatch(w):events.append('run'+w['id']);return {'status':'uncertain'}
            parallel.execute([work(1),work(2,name),work(3,'notion.search')],dispatch,lambda w,r:events.append('settle'+w['id']))
            self.assertEqual(events,['run1','settle1','run2','settle2','run3','settle3'])

    def test_lazy_claims_bounded_and_no_retry(self):
        outstanding=set();seen=[]
        def claims():
            for i in range(10):
                self.assertLess(len(outstanding),2);outstanding.add(str(i));yield work(i,actor=str(i))
        def dispatch(w):seen.append(w['id']);return {'status':'unavailable'}
        parallel.execute(claims(),dispatch,lambda w,r:outstanding.remove(w['id']))
        self.assertEqual(len(seen),len(set(seen)));self.assertFalse(outstanding)


class BackgroundIdentity(GoalAutomation):
    def test_background_does_not_require_http_identity(self):
        self.create();self.approve()
        self.app.identify=lambda:(_ for _ in ()).throw(RuntimeError('NO_HTTP_REQUEST'))
        def execute(host,actor,*args,**kwargs):
            self.assertEqual(host.identify(),actor);return self.run_ready()
        with patch.object(ops,'run',side_effect=execute):self.assertEqual(flow.tick(self.app,self.now),1)
        self.assertTrue(self.goal_value()['milestones'][0]['completed'])

    def test_identity_revocation_rechecked_and_late_result_retained(self):
        self.create();self.approve()
        def execute(host,actor,*args,**kwargs):
            self.c.execute('UPDATE personal_goal_grants SET enabled=0');self.c.commit()
            with self.assertRaisesRegex(ValueError,'APPROVAL_CHANGED'):host.identify()
            return self.run_ready()
        with patch.object(ops,'run',side_effect=execute):flow.tick(self.app,self.now)
        self.assertFalse(self.goal_value()['milestones'][0]['completed'])
        row=self.c.execute('SELECT * FROM personal_goal_runs').fetchone()
        self.assertEqual(row['state'],'suspended')
        self.assertEqual(self.app.unseal('owner','goal-run:'+row['id'],row['document'])['result']['status'],'ready')

    def test_deleted_source_blocks_dispatch(self):
        self.create();self.approve()
        self.c.execute("INSERT INTO deleted_conversations VALUES('owner','thread')");self.c.commit()
        with patch.object(ops,'run') as execute:
            self.assertEqual(flow.tick(self.app,self.now),0);execute.assert_not_called()

    def test_source_deleted_in_flight_cannot_complete_step(self):
        self.create();self.approve()
        def execute(*args,**kwargs):
            self.c.execute("INSERT INTO deleted_conversations VALUES('owner','thread')");self.c.commit()
            return self.run_ready()
        with patch.object(ops,'run',side_effect=execute):flow.tick(self.app,self.now)
        self.assertFalse(self.goal_value()['milestones'][0]['completed'])
        self.assertEqual(self.c.execute('SELECT state FROM personal_goal_runs').fetchone()[0],'suspended')

    def test_two_real_goals_overlap_with_separate_sqlite_connections(self):
        self.create();self.approve();first=self.goal
        # Make a second independent approved goal, on a different provider.
        from guduu_personal.goals import goal_followup
        decision=dict(action='create',id='',revision='',title='Read project page',evidence='Read page',next_step='',completion_criteria='Page read',steps=[dict(title='Read Notion',criteria='Read available',owner='ai',depends_on=[],operation={'name':'notion.search','arguments':{'query':'project'},'acceptance':'read_ready'})])
        self.goal=goal_followup.apply(self.app,self.c,'owner','other-thread','other-turn','Read page',decision,now=self.now-80000);self.c.commit();self.approve()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'personal.sqlite3'
            with sqlite3.connect(path) as dest:self.c.backup(dest)
            @contextmanager
            def database(*,readonly=False):
                c=sqlite3.connect(path,timeout=10);c.row_factory=sqlite3.Row
                try:
                    c.execute('BEGIN IMMEDIATE' if not readonly else 'BEGIN')
                    yield c;c.commit()
                except BaseException:c.rollback();raise
                finally:c.close()
            self.app.database=database
            barrier=threading.Barrier(2)
            def execute(host,actor,*args,**kwargs):
                self.assertEqual(host.identify(),actor);barrier.wait(timeout=3);return self.run_ready()
            with patch.object(ops,'run',side_effect=execute):self.assertEqual(flow.tick(self.app,self.now),2)
            with database() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM personal_goal_runs WHERE state='succeeded'").fetchone()[0],2)
                self.assertEqual(c.execute('SELECT count(DISTINCT goal) FROM personal_goal_runs').fetchone()[0],2)


class SameGoal(GoalAutomation):
    def prepare_independent(self,limit=5):
        from guduu_personal.goals import goal_followup
        self.create()
        _,record=flow.load(self.app,self.c,'owner',self.goal)
        steps=record['goal']['milestones']
        steps[1]['depends_on']=[]
        steps[1]['operation']={'name':'notion.search','arguments':{'query':'project'},'acceptance':'read_ready'}
        goal_followup.save(self.app,self.c,'owner',record);self.c.commit();self.approve(limit=limit)

    def test_claims_share_budget_and_cannot_claim_same_step_twice(self):
        self.prepare_independent()
        first=flow.claim(self.app,'owner',self.goal,self.now)
        second=flow.claim(self.app,'owner',self.goal,self.now,parallel_with=first)
        self.assertIsNotNone(second);self.assertNotEqual(first['step'],second['step'])
        self.assertEqual(first['grant_id'],second['grant_id'])
        self.assertIsNone(flow.claim(self.app,'owner',self.goal,self.now,parallel_with=first))

    def test_budget_limit_does_not_revoke_inflight_claim(self):
        self.prepare_independent(limit=1)
        first=flow.claim(self.app,'owner',self.goal,self.now)
        self.assertIsNone(flow.claim(self.app,'owner',self.goal,self.now,parallel_with=first))
        self.assertTrue(flow.permitted(self.app,first))

    def test_dependency_is_not_claimed_until_receipt_verified(self):
        self.create();self.approve()
        first=flow.claim(self.app,'owner',self.goal,self.now)
        self.assertIsNone(flow.claim(self.app,'owner',self.goal,self.now,parallel_with=first))

    def test_actual_same_goal_overlap_with_durable_settlement(self):
        self.prepare_independent()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'personal.sqlite3'
            with sqlite3.connect(path) as dest:self.c.backup(dest)
            @contextmanager
            def database(*,readonly=False):
                c=sqlite3.connect(path,timeout=10);c.row_factory=sqlite3.Row
                try:
                    c.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE');yield c;c.commit()
                except BaseException:c.rollback();raise
                finally:c.close()
            self.app.database=database;barrier=threading.Barrier(2)
            def execute(host,actor,*args,**kwargs):
                self.assertEqual(host.identify(),actor);barrier.wait(timeout=3);return self.run_ready()
            with patch.object(ops,'run',side_effect=execute):self.assertEqual(flow.tick(self.app,self.now),2)
            with database() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM personal_goal_runs WHERE state='succeeded'").fetchone()[0],2)
                self.assertTrue(all(s['completed'] for s in flow.load(self.app,c,'owner',self.goal)[1]['goal']['milestones']))
