# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Saved outcomes, preview isolation, and independent idea conversion."""
from test_goal_followup import GoalFollowupTests
from guduu_personal.goals import goal_turn_receipts as receipts
from guduu_personal.goals import goal_followup as goals
from guduu_personal.context import conversation_associations as associations

class ReceiptTests(GoalFollowupTests):
    def test_english_receipt_keeps_chinese_goal_title(self):
        decision = dict(self.decision(), action='draft', title='閱讀筆記', completion_criteria='已核對')
        doc = {'conversation_judgment': {'goal': decision, 'reply_language': 'en'}}
        reply = receipts.render(self.app, self.c, 'owner', doc, {'settings': {'language': 'zh-Hant'}})
        self.assertIn('Goal draft (not created)', reply)
        self.assertIn('閱讀筆記', reply)
        self.assertIn('Completion criteria: 已核對', reply)

    def test_preview_cannot_save_or_claim_creation(self):
        decision=self.decision();decision['action']='draft'
        self.assertTrue(goals.valid(decision))
        self.assertIsNone(goals.apply(self.app,self.c,'owner','t','preview',decision['evidence'],decision))
        doc={'conversation_judgment':{'goal':decision},'reply':'Created successfully'}
        self.assertIn('not created',receipts.render(self.app,self.c,'owner',doc,{}))
        self.assertEqual(self.rows(),[])

    def test_exact_idea_target_survives_speculative_old_goal(self):
        idea=self.create('標題：Ship report\n\n內容：One report')
        decision=receipts.target_idea(self.decision(),[idea])
        accepted=associations.goal_decision(decision,None,[{'relation':'possible'}],[],ideas=[idea])
        ident=goals.apply(self.app,self.c,'owner','t','commit',decision['evidence'],accepted)
        self.assertEqual(ident,idea['id'])
        saved=self.rows()[0]
        self.assertEqual(saved['text'],idea['text'])
        self.assertEqual(saved['goal']['completion_criteria'],decision['completion_criteria'])
        self.assertFalse(saved['goal']['milestones'][0]['completed'])
        doc={'conversation_judgment':{'goal':decision},'goal_receipt':ident}
        reply=receipts.render(self.app,self.c,'owner',doc,{})
        self.assertIn('saved and verified',reply)
        self.assertIn('Report delivered',reply)
        self.assertIn('Draft exists',reply)
        self.assertIn('not saved',receipts.render(self.app,self.c,'other',doc,{}))

    def test_stale_target_has_no_success_receipt(self):
        idea=self.create('Ship report');decision=self.decision();decision.update(id=idea['id'],revision='stale')
        ident=goals.apply(self.app,self.c,'owner','t','commit',decision['evidence'],decision)
        self.assertIsNone(ident)
        self.assertIn('not saved',receipts.render(self.app,self.c,'owner',{'conversation_judgment':{'goal':decision},'goal_receipt':ident},{}))

    def test_auto_idea_normalizes_and_deduplicates_without_card(self):
        idea={'text':'標題：Reading\n\n內容：Three notes and one action','evidence':'My idea'}
        ident=goals.discover(self.app,self.c,'owner','t','one','My idea',idea)
        self.assertEqual(ident,goals.discover(self.app,self.c,'owner','t','two','My idea',{**idea,'text':'Reading\n\nThree notes and one action'}))
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.rows()[0]['text'],'Reading\n\nThree notes and one action')
        reply='Saved\n```guduu-action\n{"intent":"app.idea_add"}\n```\n```guduu-action\n{"intent":"app.goal_update"}\n```'
        self.assertNotIn('app.idea_add',receipts.strip_idea_add(reply))
        self.assertIn('app.goal_update',receipts.strip_idea_add(reply))

    def test_ambiguous_title_is_not_bound(self):
        idea=self.create('Ship report')
        self.assertEqual(receipts.target_idea(self.decision(),[idea,{**idea,'id':'another'}]),self.decision())

import test_main_ai_p1 as chat_fixture
from test_main_ai_p1 import judgment, service

class ChatReceiptTests(chat_fixture.ChatPlanning):
    def setUp(self):
        super().setUp()
        with service.database() as c:c.execute("DELETE FROM attachments")
    def test_chat_preview_returns_draft_and_no_saved_goal(self):
        text='Preview the plan without creating it'
        decision=dict(action='draft',id='',revision='',title='Reading',evidence=text,next_step='',completion_criteria='One page, three insights and one action',steps=[dict(title='Provide notes',criteria='Three notes provided',owner='user',depends_on=[])])
        row,_=self.send(text,{**judgment.fallback(),'needs_planning':True},lambda *a,**kw:{'goal':decision})
        self.assertIsNone(row['goal_receipt']);self.assertIn('not created',row['reply'])
        with service.database() as c:self.assertEqual(service.goal_followup.context(service,c,'one',''),[])

    def test_chat_idea_is_saved_without_confirmation(self):
        text='My original idea is a single-page reading digest'
        row,_=self.send(text,{**judgment.fallback(),'needs_planning':True},lambda *a,**kw:{'goal':None,'idea':{'text':'Title: Reading digest\nContent: One page','evidence':text}})
        self.assertIsNotNone(row['idea_receipt']);self.assertIn('Saved this idea',row['reply']);self.assertNotIn('guduu-action',row['reply'])
        with service.database() as c:
            saved=service.goal_followup.idea_context(service,c,'one')
            self.assertEqual(saved[0]['text'],'Reading digest\nOne page')

    def test_settings_turn_does_not_save_an_incidental_idea(self):
        text='Stop using my personal tag for Feed recommendations'
        row,_=self.send(text,{**judgment.fallback(),'needs_planning':True},
                        lambda *a,**kw:{'goal':None,'idea':{'text':text,'evidence':text}},
                        usage={'feature_proposal_attempted':True})
        self.assertIsNone(row['idea_receipt'])
        self.assertEqual(row['reply'],'Answer')
        with service.database() as c:
            self.assertFalse(service.goal_followup.idea_context(service,c,'one'))

    def test_collection_review_is_not_a_goal_write(self):
        text = 'Create a bookmark collection named Reading Notes Review. Show me the confirmation card first.'
        goal = dict(action='create', id='', revision='', title='Create collection', evidence=text,
                    next_step='', completion_criteria='Collection exists',
                    steps=[dict(title='Create collection', criteria='Collection exists', owner='user', depends_on=[])])
        row, _ = self.send(text, {**judgment.fallback(), 'needs_planning': True},
                           lambda *a, **kw: {'goal': goal}, usage={'feature_proposal_attempted': True})
        self.assertEqual(row['reply'], 'Answer')
        self.assertIsNone(row['goal_receipt'])
        with service.database() as c:
            self.assertEqual(service.goal_followup.context(service, c, 'one', ''), [])

    def test_missing_target_cannot_claim_success(self):
        text='Create this goal'
        decision=dict(action='create',id='missing',revision='r',title='Reading',evidence=text,next_step='',completion_criteria='One page',steps=[dict(title='Provide notes',criteria='Notes exist',owner='user',depends_on=[])])
        row,_=self.send(text,{**judgment.fallback(),'needs_planning':True},lambda *a,**kw:{'goal':decision})
        self.assertIsNone(row['goal_receipt']);self.assertIn('not saved',row['reply'])
