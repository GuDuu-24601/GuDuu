# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit planning boundaries: durable claims, revisions and no implicit execution."""
from unittest.mock import patch
import unittest
from guduu_personal.goals import idea_board
from guduu_personal.goals import goal_heartbeat
import test_idea_board as fixture


class Planning(fixture.IdeaBoard):
    def setUp(self):
        super().setUp()
        self.app.account = lambda c,a: {'enabled':True,'thread':'thread'}
        self.app.model_settings = lambda *a,**k: {}
        self.calls = 0

    def planner(self,settings,text,history,goals,ideas,**kwargs):
        self.calls += 1
        self.assertFalse(self.c.in_transaction)
        g=goals[0]
        return {'goal':dict(action='plan',id=g['id'],revision=g['revision'],title=g['title'],evidence=text[:80],next_step='Draft',completion_criteria='Reviewed report exists',steps=[dict(title='Draft report',criteria='Draft exists',owner='ai',depends_on=[]),dict(title='Review report',criteria='Owner accepts draft',owner='user',depends_on=[0])],step_updates=[],blocker='')}

    def convert(self):
        first=self.create('Prepare a report')
        return first,self.call('convert_plan',first['revision'],id=self.id,title='Report')['idea']

    def test_conversion_plans_once_and_preserves_original(self):
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=self.planner):
            first,result=self.convert()
            again=self.call('convert_plan',first['revision'],id=self.id,title='Report')['idea']
        self.assertEqual(result,again)
        self.assertEqual(self.calls,1)
        self.assertEqual(result['text'],first['text'])
        g=result['goal']
        self.assertEqual(g['status'],'planned')
        self.assertEqual(g['planning']['state'],'ready')
        self.assertEqual(len(g['milestones']),2)
        self.assertEqual(g['milestones'][1]['depends_on'],[g['milestones'][0]['id']])
        self.assertTrue(all(not s['completed'] for s in g['milestones']))
        self.assertNotIn('execution',g)

    def test_unknown_failure_keeps_goal_and_duplicate_does_not_spend(self):
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=TimeoutError) as model:
            first,result=self.convert()
            self.call('convert_plan',first['revision'],id=self.id,title='Report')
            self.assertEqual(model.call_count,1)
        self.assertEqual(result['goal']['planning']['reason'],'planning_unconfirmed')
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=self.planner):
            fixed=self.call('plan',result['revision'],id=self.id)['idea']
        self.assertEqual(fixed['goal']['id'],result['goal']['id'])
        self.assertEqual(len(fixed['goal']['milestones']),2)

    def test_late_model_cannot_overwrite_pause(self):
        def pause(*args,**kwargs):
            g=args[3][0]
            self.call('goal_state',g['revision'],id=self.id,status='paused')
            return self.planner(*args,**kwargs)
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=pause):
            _,result=self.convert()
        self.assertEqual(result['goal']['status'],'paused')
        self.assertNotIn('milestones',result['goal'])
        self.assertEqual(result['goal']['planning']['reason'],'goal_changed')

    def test_running_claim_cannot_be_replayed(self):
        def duplicate(*args,**kwargs):
            g=args[3][0]
            duplicate=self.call('plan',g['revision'],id=self.id)['idea']
            self.assertEqual(duplicate['goal']['planning']['state'],'running')
            return self.planner(*args,**kwargs)
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=duplicate):
            _,result=self.convert()
        self.assertEqual(self.calls,1)
        self.assertEqual(result['goal']['planning']['state'],'ready')

    def test_interrupted_claim_requires_new_explicit_revision_to_retry(self):
        class Interrupted(BaseException): pass
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=Interrupted):
            with self.assertRaises(Interrupted):self.convert()
        raw=self.rows()[0]
        with patch('guduu_personal.goals.idea_board.time.time',return_value=raw['goal']['planning']['started']+901):
            projected=self.rows()[0]
            self.assertEqual(projected['goal']['planning']['reason'],'planning_unconfirmed')
            with patch('guduu_personal.goals.goal_planning.plan',side_effect=self.planner):
                result=self.call('plan',projected['revision'],id=self.id)['idea']
        self.assertEqual(result['goal']['planning']['state'],'ready')
        self.assertEqual(self.calls,1)

    def test_invalid_plan_does_not_create_placeholder_steps(self):
        with patch('guduu_personal.goals.goal_planning.plan',return_value={'goal':None}):
            _,result=self.convert()
        self.assertNotIn('milestones',result['goal'])
        self.assertEqual(result['goal']['planning']['reason'],'planning_needs_details')

    def test_existing_progress_is_not_replanned(self):
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=self.planner):
            _,result=self.convert()
            with self.assertRaises(Exception):self.call('plan',result['revision'],id=self.id)
        self.assertEqual(self.calls,1)

    def test_empty_goal_is_not_ready_for_confirmation(self):
        self.assertEqual(goal_heartbeat.classify(self.app,self.c,'owner',{'status':'planned'}),('needs_input','planning_required'))
        self.assertEqual(goal_heartbeat.classify(self.app,self.c,'owner',{'status':'active','milestones':[{'id':'1','completed':True}]}),('needs_input','confirm_outcome'))


class PlanningHTTP(unittest.TestCase):
    def test_authenticated_conversion_uses_existing_dispatch_and_readback(self):
        import test_sessions
        import uuid
        test_sessions.Sessions.setUp(self)
        service=test_sessions.service
        call=lambda body=None: test_sessions.Sessions.call(self,body)
        call()
        ident=str(uuid.uuid4())
        first=call(dict(action='personal_ideas',mode='create',revision='',id=ident,text='Prepare report',created=1)).get_json()['idea']
        def choose(settings,text,history,goals,ideas,**kwargs):
            g=goals[0]
            return {'goal':dict(action='plan',id=ident,revision=g['revision'],title='Report',evidence=text[:80],next_step='Draft',completion_criteria='Draft exists',steps=[dict(title='Draft',criteria='Draft exists',owner='user',depends_on=[])])}
        with patch('guduu_personal.goals.goal_planning.plan',side_effect=choose) as planner:
            response=call(dict(action='personal_ideas',mode='convert_plan',revision=first['revision'],id=ident,title='Report'))
            self.assertEqual(response.status_code,200,response.get_json())
            goal=response.get_json()['idea']['goal']
            self.assertEqual(goal['planning']['state'],'ready')
            self.assertEqual(len(goal['milestones']),1)
            planner.assert_called_once()
        self.assertFalse(goal['milestones'][0]['completed'])

if __name__=='__main__':unittest.main()
