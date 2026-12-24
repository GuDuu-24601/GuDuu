# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from guduu_personal.discovery import idea_stage
import judgment_schema
from test_idea_board import IdeaBoard

class StageTests(IdeaBoard):
    def change(self,first,stage='aside',**overrides):
        decision=dict(id=self.id,revision=first['revision'],stage=stage,evidence='Set this aside')|overrides
        return idea_stage.apply(self.app,self.c,self.actor,'Set this aside',decision,[first])
    def test_roundtrip_preserves_original_and_count(self):
        first=self.create('Museum: three guides, two observations, one improvement')
        self.assertIsNotNone(self.change(first));aside=self.rows()[0]
        self.assertEqual(aside['stage'],'aside');self.assertNotEqual(first['revision'],aside['revision'])
        self.assertIsNotNone(self.change(aside,'inbox'));restored=self.rows()[0]
        self.assertEqual({k:v for k,v in first.items() if k!='revision'},{k:v for k,v in restored.items() if k!='revision'})
        self.assertEqual(len(self.rows()),1)
    def test_stale_and_idempotent(self):
        first=self.create();self.change(first);aside=self.rows()[0]
        self.assertIsNone(self.change(first,'inbox'));self.assertEqual(self.rows(),[aside])
        self.change(aside);self.assertEqual(self.rows(),[aside])
    def test_evidence_foreign_target_and_goal(self):
        first=self.create();self.assertIsNone(self.change(first,evidence='quoted old request'))
        self.actor='other';self.assertIsNone(self.change(first));self.actor='owner'
        goal=self.call('convert',first['revision'],id=self.id,title='Track')['idea'];self.assertIsNone(self.change(goal))
    def test_malformed_stage_drops_new_idea(self):
        first=self.create()
        value=dict(intent='reply',task_type='general',difficulty='standard',idea={'text':'duplicate','evidence':'Set this aside'},idea_stage=dict(id=self.id,revision=first['revision'],stage='deleted',evidence='Set this aside'))
        result=judgment_schema.normalize(value);self.assertNotIn('idea',result);self.assertNotIn('idea_stage',result)
    def test_schema_preserves_stage(self):
        first=self.create();value=dict(intent='reply',task_type='general',difficulty='standard',idea_stage=dict(id=self.id,revision=first['revision'],stage='aside',evidence='Set this aside'))
        self.assertEqual(judgment_schema.normalize(value),value);self.assertIn('idea_stage',judgment_schema.GOAL_FIELDS)

from test_main_ai_p1 import ChatPlanning, service, judgment
import uuid
from unittest.mock import patch

class ChatStageTests(ChatPlanning):
    def setUp(self):
        super().setUp()
        with service.database() as c:c.execute('DELETE FROM attachments')
    def test_chat_aside_restore_never_inserts_planner_duplicate(self):
        ident=str(uuid.uuid4())
        response=self.call(dict(action='personal_ideas',mode='create',revision='',id=ident,text='Museum\nThree guides; two observations; exactly one improvement.',created=100))
        first=response.json['idea']
        for index,stage in enumerate(('aside','inbox')):
            state=self.state();text='Set Museum aside' if stage=='aside' else 'Restore Museum'
            with service.database() as c:current=service.goal_followup.idea_context(service,c,'one',full=True)[0]
            decision=dict(id=ident,revision=current['revision'],stage=stage,evidence=text)
            async def generate(*a,**kw):return 'Incorrect unverified result',{}
            # Even conflicting new-idea advice cannot create a duplicate.
            plan=dict(idea_stage=decision,idea=dict(text='Museum duplicate',evidence=text))
            with patch.object(service.conversation_judgment,'choose',return_value={**judgment.fallback(),'needs_planning':True,'reply_language':'en'}),patch.object(service.goal_planning,'plan',return_value=plan),patch.object(service,'generate',generate):
                result=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id=str(index+1)*32,text=text,consent=True))
            self.assertEqual(result.status_code,200)
            turn=next(t for t in result.json['turns'] if t['id']==str(index+1)*32)
            self.assertEqual(turn['status'],'succeeded');self.assertIsNone(turn['idea_receipt'])
            self.assertIn('content is unchanged',turn['reply'])
            with service.database() as c:items=service.goal_followup.idea_context(service,c,'one',full=True)
            self.assertEqual(len(items),1);self.assertEqual(items[0]['id'],ident)
            self.assertEqual(items[0]['text'],first['text']);self.assertEqual(items[0]['stage'],stage)
