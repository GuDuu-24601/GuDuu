# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Version-bound, exact-substring proposals never mutate the owner snapshot."""
import asyncio
import copy
import json
import unittest
from guduu_personal.execution import agent_loop
from guduu_personal.discovery import idea_proposals
from guduu_personal.catalog import personal_tools
from test_agent_loop import scripted

class VerifiedProposals(unittest.TestCase):
    def setUp(self):
        self.original='Museum Comparison: '+('Long original text. '*35)+'Compare three museum guides; keep three observations.'
        self.data={'ideas':[dict(id='idea',revision='real-revision',text=self.original,stage='inbox')]}
        self.surface=dict(version=3,context='current',actions=list(idea_proposals.INTENTS))
        self.session=idea_proposals.Session(self.data,self.surface)
    def test_named_delete_confirmation_resolves_before_generation(self):
        request = 'Show me the deletion confirmation card for my saved idea Museum Comparison. Wait for my confirmation before deleting it.'
        before = copy.deepcopy(self.data)
        card = self.session.requested_delete(request)
        self.assertEqual(self.session.prepare_delete({'title':'Museum Comparison'})['card'], card)
        self.assertEqual(card['params'], dict(id='idea', revision='real-revision', context='current'))
        self.assertEqual(self.session.validate('Could not find it.')['card'], card)
        self.assertIsNone(self.session.validate('Review this:\n```guduu-action\n'+json.dumps(card)+'\n```'))
        self.assertEqual(self.data, before)
        for invalid in ('Do not '+request, request.replace('Museum Comparison', 'Museum'), request+' Instead cancel.'):
            self.assertIsNone(idea_proposals.Session(self.data,self.surface).requested_delete(invalid))
        self.data['ideas'].append(dict(self.data['ideas'][0], id='second'))
        self.assertIsNone(idea_proposals.Session(self.data,self.surface).requested_delete(request))
        self.assertIsNone(idea_proposals.Session(self.data,{}).requested_delete(request))

    def prepared(self):
        return self.session.edit(dict(id='idea',before='three museum guides',after='four museum guides'))['card']
    def test_exact_patch_preserves_title_and_text_beyond_500(self):
        before=copy.deepcopy(self.data);card=self.prepared()
        self.assertEqual(card['params']['text'],self.original.replace('three museum guides','four museum guides'))
        self.assertEqual(card['params']['revision'],'real-revision')
        self.assertEqual(self.data,before)
        self.assertIsNone(self.session.validate('```guduu-action\n'+json.dumps(card)+'\n```'))
    def test_invented_revision_or_dropped_title_rejected(self):
        for key,value in [('revision','invented'),('text','Compare four museum guides')]:
            card=self.prepared();card=copy.deepcopy(card);card['params'][key]=value
            self.assertIsNotNone(self.session.validate('```guduu-action\n'+json.dumps(card)+'\n```'))
    def test_unprepared_valid_looking_card_rejected(self):
        card=self.prepared()
        other=idea_proposals.Session(self.data,self.surface)
        self.assertIsNotNone(other.validate('```guduu-action\n'+json.dumps(card)+'\n```'))
    def test_missing_ambiguous_foreign_and_noop_edits_fail(self):
        for args in [dict(id='foreign',before='three',after='four'),dict(id='idea',before='three',after='four'),dict(id='idea',before='absent',after='four'),dict(id='idea',before='three museum guides',after='three museum guides')]:
            with self.subTest(args=args),self.assertRaises(ValueError):self.session.edit(args)
    def test_action_unavailable_and_goal_linked_fail(self):
        self.assertEqual(idea_proposals.Session(self.data,{}).tools(),[])
        with self.assertRaises(ValueError):idea_proposals.Session(self.data,{}).delete({'id':'idea'})
        self.session.ideas['idea']['goal']={'status':'active'}
        with self.assertRaises(ValueError):self.prepared()
    def test_guard_recovers_skipped_read_without_executing_write(self):
        bad=dict(intent='app.idea_edit',title='Review',params=dict(id='idea',revision='invented',context='current',text='dropped title'))
        card=self.prepared();self.session.prepared=[]
        calls=['```guduu-action\n'+json.dumps(bad)+'\n```',
               '<guduu_action>'+json.dumps(dict(tool='prepare_idea_edit',arguments=dict(id='idea',before='three museum guides',after='four museum guides')))+'</guduu_action>',
               '```guduu-action\n'+json.dumps(card)+'\n```']
        seen=[];before=copy.deepcopy(self.data)
        reply,_,trace=asyncio.run(agent_loop.run(scripted(calls,seen),'sys',[],'change only guides',tools=self.session.tools(),validate_final=self.session.validate))
        self.assertEqual(trace,[{'tool':'proposal_validation','status':'error'},{'tool':'prepare_idea_edit','status':'ok'}])
        self.assertIn('UNVERIFIED_IDEA_PROPOSAL',seen[1][-1]['content'])
        self.assertEqual(self.data,before)
        self.assertIsNone(self.session.validate(reply))
    def test_invalid_final_cards_still_obey_call_limit(self):
        bad='```guduu-action\n'+json.dumps(dict(intent='app.idea_delete',params={}))+'\n```'
        with self.assertRaisesRegex(RuntimeError,'INVALID_REPLY'):
            asyncio.run(agent_loop.run(scripted([bad]*4,[]),'sys',[],'x',tools=self.session.tools(),max_steps=2,validate_final=self.session.validate))
    def test_delete_preparation_is_inert(self):
        before=copy.deepcopy(self.data);result=self.session.delete({'id':'idea'})
        self.assertFalse(result['executed']);self.assertTrue(result['requires_confirmation'])
        self.assertEqual(self.data,before)

    def test_foreign_tool_transport_is_not_shown_as_answer(self):
        seen=[]
        replies=['<｜｜DSML｜｜ calls>invalid</｜｜DSML｜｜ calls>', 'No action executed.']
        reply,_,trace=asyncio.run(agent_loop.run(scripted(replies,seen),'sys',[],'x',tools=self.session.tools()))
        self.assertEqual(reply,'No action executed.')
        self.assertIn('UNSUPPORTED_TOOL_TRANSPORT',seen[1][-1]['content'])
        self.assertEqual(trace,[{'tool':'proposal_validation','status':'error'}])

    def test_apology_after_rejection_must_continue_to_preparation(self):
        bad='```guduu-action\n'+json.dumps(dict(intent='app.idea_edit',params={}))+'\n```'
        card=self.prepared(); self.session.prepared=[]
        replies=[bad, 'I will verify the original first.',
                 '<guduu_action>'+json.dumps(dict(tool='prepare_idea_edit',arguments=dict(id='idea',before='three museum guides',after='four museum guides')))+'</guduu_action>',
                 '```guduu-action\n'+json.dumps(card)+'\n```']
        reply,_,trace=asyncio.run(agent_loop.run(scripted(replies,[]),'sys',[],'edit',tools=self.session.tools(),validate_final=self.session.validate))
        self.assertEqual([t['tool'] for t in trace],['proposal_validation','proposal_validation','prepare_idea_edit'])
        self.assertIn('real-revision',reply)

    def test_prepared_card_cannot_be_silently_dropped(self):
        self.prepared()
        self.assertIsNotNone(self.session.validate('I will verify it.'))

    def test_persistent_apology_is_bounded(self):
        bad='```guduu-action\n'+json.dumps(dict(intent='app.idea_edit',params={}))+'\n```'
        seen=[]
        with self.assertRaisesRegex(RuntimeError,'INVALID_REPLY'):
            asyncio.run(agent_loop.run(scripted([bad]+['I will check.']*4,seen),'sys',[],'edit',tools=self.session.tools(),max_steps=3,validate_final=self.session.validate))
        self.assertEqual(len(seen),4)

    def test_real_preparation_failure_allows_clarification(self):
        self.session.recovery_pending=True
        with self.assertRaises(ValueError):
            self.session.prepare_edit(dict(id='idea',before='missing text',after='replacement'))
        self.assertIsNone(self.session.validate('Which exact phrase should I replace? No change was saved.'))

    def test_ordinary_reply_does_not_require_a_card(self):
        self.assertIsNone(self.session.validate('Hello.'))

    def test_mixed_transport_and_prose_do_not_escape_as_final(self):
        malformed=[
            '<guduu_action>{"tool":"prepare_idea_edit","arguments":{}}</｜｜DSML｜｜ parameter>',
            'I will do this: <guduu_action>{"tool":"prepare_idea_edit","arguments":{}}</guduu_action>',
            '<guduu_action>{"tool":"prepare_idea_edit","arguments":{}}',
        ]
        for bad in malformed:
            with self.subTest(bad=bad):
                seen=[]
                reply,_,trace=asyncio.run(agent_loop.run(scripted([bad,'No tool executed.'],seen),'sys',[],'x',tools=self.session.tools()))
                self.assertEqual(reply,'No tool executed.')
                self.assertEqual(trace,[{'tool':'proposal_validation','status':'error'}])
                self.assertIn('UNSUPPORTED_TOOL_TRANSPORT',seen[1][-1]['content'])

    def test_malformed_preparation_cannot_end_with_apology(self):
        malformed='<guduu_action>{"tool":"prepare_idea_edit","arguments":{}}</｜｜DSML｜｜ parameter>'
        self.assertIsNotNone(self.session.validate(malformed))
        self.assertIsNotNone(self.session.validate('I will verify the original.'))
