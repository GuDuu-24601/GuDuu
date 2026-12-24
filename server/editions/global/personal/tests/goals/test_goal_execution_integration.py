# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The real private chat endpoint binds, generates, verifies and reviews a file."""
import json
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.goals import goal_followup
service=fixture.service

class GoalExecutionIntegration(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self);self.state()
        with service.database() as c:
            for table in ('personal_goal_execution','personal_ideas','personal_associations'):c.execute('DELETE FROM '+table)
            decision=dict(action='create',id='',revision='',title='Deliver report',evidence='Deliver report',next_step='',completion_criteria='Report delivered',steps=[dict(title='Draft',criteria='Draft reviewed',owner='ai',depends_on=[])])
            self.goal=goal_followup.apply(service,c,'one','earlier','plan','Deliver report',decision,now=100)
    def test_generation_readback_review_and_snapshot_are_connected(self):
        state=self.state()
        with service.database() as c:goal=goal_followup.context(service,c,'one',state['thread'])[0]
        choice=dict(intent='reply',task_type='writing',difficulty='standard',goal_execution=dict(goal=self.goal,revision=goal['revision'],step=goal['steps'][0]['id'],evidence='Generate report.md'))
        async def generate(*args,**kwargs):return json.dumps(dict(name='report.md',content='Report content')),{}
        with patch.object(service.conversation_judgment,'choose',return_value=choice),patch.object(service,'generate',generate):
            result=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='e'*32,text='Generate report.md',consent=True))
        self.assertEqual(result.status_code,200,result.get_json())
        data=result.get_json();self.assertEqual(data['turns'][0]['status'],'succeeded')
        event=data['goal_execution_events'][0];self.assertEqual(event['state'],'awaiting_review')
        self.assertEqual(event['files'][0]['digest'],data['turns'][0]['generated_file']['digest'])
        accepted=self.call(dict(action='goal_execution_review',turn=event['turn'],revision=event['revision']))
        self.assertEqual(accepted.status_code,200)
        goal=accepted.get_json()['idea']['goal'];self.assertTrue(goal['milestones'][0]['completed'])
        self.assertEqual(goal['status'],'active');self.assertEqual(goal['execution']['reason'],'confirm_goal_outcome')
        self.assertEqual(self.state()['goal_execution_events'],[])
    def test_foreign_actor_cannot_review_another_owners_event(self):
        self.assertEqual(self.call(dict(action='goal_execution_review',turn='e'*32,revision='old'),actor='two').status_code,404)
