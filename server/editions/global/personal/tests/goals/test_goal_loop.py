# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import time
from datetime import datetime,timezone
from unittest.mock import patch
from test_idea_board import IdeaBoard
from guduu_personal.goals import goal_followup as g

def decision(**updates):
    value=dict(action='create',id='',revision='',title='Publish report',evidence='Prepare the report',next_step='',completion_criteria='The reviewed report is delivered',blocker='',steps=[dict(title='Draft report',criteria='Draft exists',owner='ai',depends_on=[]),dict(title='Review and deliver',criteria='Recipient has the reviewed report',owner='user',depends_on=[0])],step_updates=[])
    value.update(updates);return value

class GoalLoopTests(IdeaBoard):
    def setUp(self):
        super().setUp();g.install(self.c);self.c.commit()
        self.now=datetime(2026,11,28,12,tzinfo=timezone.utc).timestamp()
    def create_goal(self,title='Publish report',turn='turn',thread='thread'):
        with self.app.database() as c:return g.apply(self.app,c,'owner',thread,turn,'Prepare the report',decision(title=title),now=self.now)
    def update(self,ident,**kw):
        r=next(x for x in self.rows() if x['id']==ident)
        d=decision(action='progress',id=ident,revision=r['revision'],steps=[],evidence='The draft is done',**kw)
        with self.app.database() as c:return g.apply(self.app,c,'owner','thread','followup',d['evidence'],d,now=self.now+100)
    def test_create_plan_deduplicates_and_indexes_across_own_threads(self):
        ident=self.create_goal();self.assertEqual(ident,self.create_goal(turn='another'))
        row=self.rows()[0];steps=row['goal']['milestones']
        self.assertEqual(steps[1]['depends_on'],[steps[0]['id']]);self.assertFalse(any(s['completed'] for s in steps))
        self.assertEqual(len(g.context(self.app,self.c,'owner','new-thread')),1)
        self.assertEqual(g.context(self.app,self.c,'other','thread'),[])
    def test_step_evidence_and_dependency(self):
        ident=self.create_goal();steps=self.rows()[0]['goal']['milestones']
        self.assertIsNone(self.update(ident,step_updates=[dict(id=steps[1]['id'],completed=True,evidence='The draft is done')]))
        self.assertIsNotNone(self.update(ident,step_updates=[dict(id=steps[0]['id'],completed=True,evidence='The draft is done')]))
        value=self.rows()[0]['goal'];self.assertTrue(value['milestones'][0]['completed']);self.assertEqual(value['next_step'],'Review and deliver')
        self.assertEqual(value['milestones'][0]['completion_evidence']['source'],'user')
    def test_promise_or_foreign_quote_does_not_supply_evidence(self):
        ident=self.create_goal();row=self.rows()[0];step=row['goal']['milestones'][0]
        d=decision(action='progress',id=ident,revision=row['revision'],steps=[],evidence='I will do it',step_updates=[dict(id=step['id'],completed=True,evidence='Done')])
        with self.app.database() as c:self.assertIsNone(g.apply(self.app,c,'owner','thread','next','I will do it',d))
        self.assertFalse(self.rows()[0]['goal']['milestones'][0]['completed'])
    def test_complete_needs_all_steps_then_outcome_evidence(self):
        ident=self.create_goal();row=self.rows()[0]
        d=decision(action='complete',id=ident,revision=row['revision'],steps=[],evidence='Delivered')
        with self.app.database() as c:g.apply(self.app,c,'owner','thread','next','Delivered',d,now=self.now+100)
        self.assertEqual(self.rows()[0]['goal']['status'],'active')
        row=self.rows()[0];d['revision']=row['revision'];d['step_updates']=[dict(id=s['id'],completed=True,evidence='Delivered') for s in row['goal']['milestones']]
        with self.app.database() as c:g.apply(self.app,c,'owner','thread','next','Delivered',d,now=self.now+100)
        self.assertEqual(self.rows()[0]['goal']['status'],'completed');self.assertEqual(g.tick(self.app,self.now+g.DAY),0)
    def test_daily_cycles_all_threads_no_same_day_duplicates(self):
        self.create_goal();self.create_goal(title='Second goal',turn='second',thread='second-thread')
        self.assertEqual(g.tick(self.app,self.now),0)
        self.assertEqual(g.tick(self.app,self.now+g.DAY),2)
        self.assertEqual(g.tick(self.app,self.now+g.DAY+60),0)
        self.assertEqual(g.tick(self.app,self.now+2*g.DAY),2)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_reviews').fetchone()[0],4)
        self.assertEqual(len(g.inbox(self.app,self.c,'owner','any-thread')),2)
    def test_pause_stops_reviews_and_progress_does_not_resume(self):
        ident=self.create_goal();row=self.rows()[0];self.call('goal_state',row['revision'],id=ident,status='paused')
        self.update(ident)
        self.assertEqual(self.rows()[0]['goal']['status'],'paused');self.assertEqual(g.tick(self.app,self.now+g.DAY),0)
    def test_idea_discovery_is_separate_and_idempotent(self):
        value=dict(text='Build a garden',evidence='A garden might be nice')
        with self.app.database() as c:
            first=g.discover(self.app,c,'owner','thread','idea','A garden might be nice',value)
            self.assertEqual(first,g.discover(self.app,c,'owner','thread','another','A garden might be nice',value))
            self.assertIsNone(g.discover(self.app,c,'owner','thread','bad','Something else',value))
        self.assertIsNone(self.rows()[0]['goal']);self.assertEqual(self.rows()[0]['source']['thread'],'thread')
    def test_schedule_conflict_timezone_and_quiet_hours(self):
        config={**g.DEFAULT_SETTINGS,'timezone':'America/Los_Angeles'}
        result=g.handle_settings(self.app,'owner',dict(action='goal_schedule',revision='',settings=config))
        with self.assertRaises(self.app.Rejected):g.handle_settings(self.app,'owner',dict(action='goal_schedule',revision='',settings={**config,'hour':10}))
        for change in ({'timezone':'Invalid/Zone'},{'hour':23}):
            with self.assertRaises(self.app.Rejected):g.handle_settings(self.app,'owner',dict(action='goal_schedule',revision=result['goal_schedule']['revision'],settings={**config,**change}))
    def test_disabled_delivery_still_reviews_each_day(self):
        self.create_goal()
        g.handle_settings(self.app,'owner',dict(action='goal_schedule',revision='',settings={**g.DEFAULT_SETTINGS,'enabled':False}))
        self.assertEqual(g.tick(self.app,self.now+g.DAY),0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_goal_reviews').fetchone()[0],1)
        self.assertEqual(g.inbox(self.app,self.c,'owner'),[])
    def test_history_reads_only_explicit_links_and_excludes_deleted_threads(self):
        ident=self.create_goal()
        self.c.execute('CREATE TABLE turns(actor TEXT,id TEXT,thread TEXT,status TEXT,document TEXT)')
        self.c.execute('CREATE TABLE deleted_conversations(actor TEXT,id TEXT)')
        for actor,turn,thread in [('owner','turn','thread'),('owner','unrelated','thread'),('other','turn','thread')]:
            self.c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',(actor,turn,thread,'succeeded',self.app.seal(actor,turn,dict(text=turn,reply='result'))))
        self.c.commit()
        self.assertEqual([x['turn'] for x in g.history(self.app,self.c,'owner',self.rows()[0]['goal'])],['turn'])
        self.c.execute('INSERT INTO deleted_conversations VALUES(?,?)',('owner','thread'))
        self.assertEqual(g.history(self.app,self.c,'owner',self.rows()[0]['goal']),[])
    def test_manual_step_edit_preserves_plan_metadata(self):
        ident=self.create_goal();row=self.rows()[0];step=row['goal']['milestones'][0]
        updated=self.call('milestone',row['revision'],id=ident,milestone_id=step['id'],title='Better draft',completed=True)['idea']
        self.assertEqual(updated['goal']['milestones'][0]['criteria'],'Draft exists')
        with self.assertRaises(self.app.Rejected):self.call('goal_state',updated['revision'],id=ident,status='completed')

    def test_existing_idea_converts_in_place_and_retains_source(self):
        with self.app.database() as c:ident=g.discover(self.app,c,'owner','ideas','thought','Prepare the report',dict(text='Report idea',evidence='Prepare the report'),now=self.now)
        row=self.rows()[0]
        with self.app.database() as c:self.assertEqual(g.apply(self.app,c,'owner','thread','commit','Prepare the report',decision(id=ident,revision=row['revision']),now=self.now),ident)
        row=self.rows()[0];self.assertEqual(len(self.rows()),1);self.assertEqual(row['source']['turn'],'thought');self.assertEqual(len(row['goal']['milestones']),2)
    def test_legacy_goal_gets_plan_without_replacing_progress(self):
        self.create_goal();row=self.rows()[0]
        with self.app.database() as c:self.assertIsNone(g.apply(self.app,c,'owner','thread','replace','Prepare the report',decision(action='plan',id=row['id'],revision=row['revision']),now=self.now))
        value={k:v for k,v in row.items() if k!='revision'};value['goal'].pop('milestones')
        with self.app.database() as c:g.save(self.app,c,'owner',value)
        row=self.rows()[0]
        with self.app.database() as c:self.assertEqual(g.apply(self.app,c,'owner','thread','plan','Prepare the report',decision(action='plan',id=row['id'],revision=row['revision']),now=self.now),row['id'])
        self.assertEqual(len(self.rows()[0]['goal']['milestones']),2)

    def test_disabling_summary_hides_already_delivered_cards(self):
        self.create_goal();g.tick(self.app,self.now+g.DAY)
        self.assertEqual(len(g.inbox(self.app,self.c,'owner')),1)
        g.handle_settings(self.app,'owner',dict(action='goal_schedule',revision='',settings={**g.DEFAULT_SETTINGS,'enabled':False}))
        self.assertEqual(g.inbox(self.app,self.c,'owner'),[])
    def test_local_review_time_is_not_utc_time(self):
        self.create_goal()
        g.handle_settings(self.app,'owner',dict(action='goal_schedule',revision='',settings={**g.DEFAULT_SETTINGS,'timezone':'America/Los_Angeles'}))
        self.assertEqual(g.tick(self.app,datetime(2026,11,29,16,tzinfo=timezone.utc).timestamp()),0)
        self.assertEqual(g.tick(self.app,datetime(2026,11,29,17,tzinfo=timezone.utc).timestamp()),1)
