# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.goals import goal_followup as goals
from guduu_personal.goals import goal_automation as flow
from guduu_personal.goals import goal_replanning as reasoning
from guduu_personal.goals import goal_operations as ops
from guduu_personal.billing import task_budget
service=fixture.service

class Replanning(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self);self.state()
        meter=patch.object(service,'metering_available',return_value=True);meter.start();self.addCleanup(meter.stop)
        with service.database() as c:
            for table in ('personal_ideas','personal_goal_grants','personal_goal_runs','personal_goal_reasoning'):c.execute('DELETE FROM '+table)
            d=dict(action='create',id='',revision='',title='Read project',evidence='Read project',next_step='',completion_criteria='Read result reviewed',steps=[dict(title='Read mail',criteria='Mail read',owner='ai',depends_on=[],operation=dict(name='gmail.read',arguments={},acceptance='read_ready'))])
            self.goal=goals.apply(service,c,'one','thread','create','Read project',d,now=100)
            row,_=flow.load(service,c,'one',self.goal);revision=row['revision']
        with patch.object(ops,'binding',return_value='scope'):
            self.call(dict(action='goal_automation',goal=self.goal,revision=revision,enabled=True,max_actions=3,finish='review'))
        with patch.object(ops,'run',return_value={'status':'unavailable','reason':'read_failed'}):flow.tick(service,1000)
    def enable(self):
        state=self.state();self.call(dict(action='goal_reasoning_settings',revision=state['revision'],enabled=True))
    def proposal(self,*args,**kw):
        task_budget.ensure_dispatch()
        g=kw['goals'][0]
        return {'intent':'reply','task_type':'general','difficulty':'standard','goal':dict(action='replan',id=g['id'],revision=g['revision'],title=g['title'],evidence='Propose replacement unfinished steps',next_step='',completion_criteria=g['completion_criteria'],steps=[dict(title='Check repo',criteria='Repository inventory reviewed',owner='ai',depends_on=[],operation=dict(name='github.repositories',arguments={},acceptance='review'))])}
    def test_revoking_reasoning_invalidates_an_existing_proposal(self):
        self.enable()
        with patch.object(service.conversation_judgment,'choose',side_effect=self.proposal):
            reasoning.tick(service,2000)
        event=self.state()['goal_replans'][0]
        self.assertEqual(event['reason'],'Propose replacement unfinished steps')
        self.call(dict(action='goal_reasoning_settings',revision=self.state()['revision'],enabled=False))
        result=self.call(dict(action='goal_replan_accept',revision=event['revision'],proposal=event['id'],consent=True))
        self.assertEqual(result.status_code,409)

    def test_opt_in_revision_changes_metadata_and_revokes_execution(self):
        state=self.state()
        self.call(dict(action='goal_reasoning_settings',revision=state['revision'],enabled=True,auto_revision=True))
        with patch.object(service.conversation_judgment,'choose',side_effect=self.proposal):
            self.assertEqual(reasoning.tick(service,2000),1)
        with service.database() as c:
            _,record=flow.load(service,c,'one',self.goal)
            self.assertEqual(record['goal']['plan_version'],2)
            self.assertEqual(record['goal']['plan_history'][0]['reason'],'Propose replacement unfinished steps')
            self.assertEqual(record['goal']['milestones'][0]['title'],'Check repo')
            self.assertFalse(flow.grant(service,c,'one',self.goal)[0]['enabled'])
        with patch.object(ops,'run') as execute:
            flow.tick(service,2001)
            execute.assert_not_called()

    def test_unknown_model_outcome_is_not_retried_next_day(self):
        self.enable()
        with patch.object(service.conversation_judgment,'choose',side_effect=TimeoutError()) as choose:
            reasoning.tick(service,2000);reasoning.tick(service,2000+86400)
            self.assertEqual(choose.call_count,1)
        self.assertEqual(self.state()['goal_replans'][0]['state'],'needs_input')
    def test_revocation_during_inference_discards_proposal(self):
        self.enable()
        def choose(*args,**kw):
            value=self.proposal(*args,**kw)
            state=self.state();self.call(dict(action='goal_reasoning_settings',revision=state['revision'],enabled=False))
            return value
        with patch.object(service.conversation_judgment,'choose',side_effect=choose):reasoning.tick(service,2000)
        self.assertEqual(self.state()['goal_replans'],[])
    def test_arbitrary_background_task_is_not_authorized(self):
        token=task_budget.begin(service,'one','f'*32);background=task_budget.background_scope.set(True)
        try:
            for mode in ('0','1'):
                with patch.dict('os.environ',PERSONAL_UNIFIED_USAGE=mode):
                    with self.assertRaisesRegex(RuntimeError,'TASK_STOPPED'):task_budget.ensure_dispatch()
        finally:task_budget.background_scope.reset(background);task_budget.end(token)

    def test_unmetered_runtime_cannot_enable_background_calls(self):
        with patch.object(service,'metering_available',return_value=False):
            state=self.state();result=self.call(dict(action='goal_reasoning_settings',revision=state['revision'],enabled=True))
            self.assertEqual(result.status_code,409)

    def test_foreign_or_malformed_proposal_cannot_be_accepted(self):
        self.assertEqual(self.call(dict(action='goal_replan_accept',revision='old',proposal={},consent=True)).status_code,400)
        self.assertEqual(self.call(dict(action='goal_replan_accept',revision='old',proposal='a'*32,consent=True),actor='other').status_code,409)
