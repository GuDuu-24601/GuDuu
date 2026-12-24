# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The real send route completes an existing legacy goal, with saved readback."""
import json
import unittest
from unittest.mock import patch
from test_native_capabilities import surface
from guduu_personal.catalog import native_capabilities
import uuid
import test_main_ai_p1 as fixture
from guduu_personal.goals import idea_board
from guduu_personal.goals import goal_followup

class ChatCompletion(unittest.TestCase):
    call=fixture.ChatPlanning.call
    state=fixture.ChatPlanning.state
    setUp=fixture.ChatPlanning.setUp
    send=fixture.ChatPlanning.send
    def run_completion(self,steps):
        ident=str(uuid.uuid4());revision=str(uuid.uuid4())
        goal=dict(id=str(uuid.uuid4()),title='Acceptance goal',status='planned',milestones=steps,created=1,completion_criteria='Owner accepts the report')
        value=dict(id=ident,text='Original title and idea',created=1,stage='converted',goal=goal)
        with fixture.service.database() as c:
            c.execute('INSERT INTO personal_ideas VALUES(?,?,?,?)',('one',ident,revision,fixture.service.seal('one',idea_board.KIND+ident,value)))
        text='I confirm the existing goal is fully completed and accepted. Mark it completed without creating a new goal or running any task.'
        decision=dict(action='complete',id=ident,revision=revision,title='Acceptance goal',evidence=text,next_step='')
        report = surface()
        report.update(version=3, actions=list(native_capabilities.V3_ACTIONS),
                      permissions=dict.fromkeys(('microphone', 'speech', 'notifications'), 'unknown'))
        card = dict(intent='app.goal_update', title='Complete goal',
                    params=dict(context=report['context'], id=ident, revision='invalid-device-revision',
                                mode='state', status='completed'))
        async def generate(*args, **kwargs):
            return 'Confirm on your device.\n```guduu-action\n' + json.dumps(card) + '\n```', {}
        state = self.state()
        with patch.object(fixture.service.conversation_judgment, 'choose', return_value={**fixture.judgment.fallback(), 'needs_planning': True}), \
             patch.object(fixture.service.goal_planning, 'plan', return_value={'goal': decision}), \
             patch.object(fixture.service, 'generate', generate):
            response = self.call(dict(action='send', revision=state['revision'], thread=state['thread'],
                                      id='a'*32, text=text, consent=True, client_surface=report))
        self.assertEqual(response.status_code, 200)
        row = response.json['turns'][0]
        self.assertNotIn('guduu-action', row['reply'])
        with fixture.service.database(readonly=True) as c:
            saved=c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?',('one',ident)).fetchone()
            content=fixture.service.unseal('one',idea_board.KIND+ident,saved['document'])
            count=c.execute('SELECT count(*) FROM personal_ideas WHERE actor=?',('one',)).fetchone()[0]
        self.assertEqual(count,1);self.assertEqual(content['text'],value['text'])
        return row,content
    def test_legacy_planned_goal_with_done_step_saves_completion(self):
        row,value=self.run_completion([dict(id=str(uuid.uuid4()),title='Review report',completed=True)])
        self.assertIn('Goal completed and verified',row['reply']);self.assertEqual(row['status'],'succeeded');self.assertIsNotNone(row.get('goal_receipt'))
        self.assertEqual(value['goal']['status'],'completed');self.assertFalse(value['goal']['followup_enabled'])
    def test_unfinished_steps_do_not_complete(self):
        _,value=self.run_completion([dict(id=str(uuid.uuid4()),title='Review report',completed=False)])
        self.assertNotEqual(value['goal']['status'],'completed')
    def test_empty_goal_does_not_complete(self):
        _,value=self.run_completion([])
        self.assertNotEqual(value['goal']['status'],'completed')

    def test_tool_snapshot_preserves_full_text_but_index_stays_bounded(self):
        ident=str(uuid.uuid4());text='Title: '+('Original detail. '*100)
        value=dict(id=ident,text=text,stage='inbox',goal=None)
        with fixture.service.database() as c:
            c.execute('INSERT INTO personal_ideas VALUES(?,?,?,?)',('one',ident,str(uuid.uuid4()),fixture.service.seal('one',idea_board.KIND+ident,value)))
            index=goal_followup.idea_context(fixture.service,c,'one')
            detail=goal_followup.idea_context(fixture.service,c,'one',full=True)
        self.assertEqual(len(index[0]['text']),500)
        self.assertEqual(detail[0]['text'],text)
