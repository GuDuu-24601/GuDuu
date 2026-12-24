# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real-state preparation, bounded recovery and no write before confirmation."""
import asyncio
import copy
import json
import uuid
import unittest
from pathlib import Path
from guduu_personal.execution import agent_loop
from guduu_personal.catalog import feature_proposals
from guduu_personal.execution.tool_protocol import Tool
from test_agent_loop import scripted


def block(card):
    return '```guduu-action\n'+json.dumps(card)+'\n```'

class FeatureProposals(unittest.TestCase):
    def setUp(self):
        self.state={'feature':'interests','token':'a'*64,'value':{'enabled':True,'revision':'real'}}
        self.reads=[]
        async def read(args):
            self.reads.append(args)
            return copy.deepcopy(self.state)
        self.reader=Tool('feature_state','Read settings',{'feature':{'description':'Feature','required':True}},read)
        self.surface={'version':3,'context':'real-device','actions':list(feature_proposals.INTENTS)}
        self.session=feature_proposals.Session([self.reader],self.surface)
        self.command={'operation':'interest_preferences','enabled':False}

    def prepare(self):
        return asyncio.run(self.session.prepare({'command':json.dumps(self.command)}))

    def test_live_read_supplies_token_and_device_context_without_mutation(self):
        original=copy.deepcopy(self.state);result=self.prepare();card=result['card']
        self.assertEqual(self.reads,[{'feature':'interests'}])
        self.assertEqual(card['intent'],'app.feature_update')
        self.assertEqual(card['params'],dict(context='real-device',token='a'*64,command=self.command))
        self.assertEqual(self.state,original)
        self.assertFalse(result['executed']);self.assertTrue(result['requires_confirmation'])
        self.assertTrue(result['current']['enabled'])
        self.assertIsNone(self.session.validate(block(card)))

    def test_routine_card_needs_client_support_and_gets_normalized_content(self):
        self.state={'feature':'routines','token':'b'*64,'value':{'revision':'r','items':[]}}
        self.command={'operation':'routine_save','routine':{'id':'','name':' Morning ','instruction':'Say hi.\n',
                      'schedule':{'timezone':'UTC','hour':8,'minute':5,'weekdays':[5,1]}}}
        with self.assertRaises(ValueError):self.prepare()
        self.surface['routine_cards']=True
        card=self.prepare()['card']
        routine=card['params']['command']['routine']
        self.assertEqual(str(uuid.UUID(routine['id'])),routine['id'])
        self.assertEqual((routine['name'],routine['instruction'],routine['schedule']['weekdays']),('Morning','Say hi.',[1,5]))
        self.assertEqual(self.reads[-1],{'feature':'routines'})
        self.assertIsNone(self.session.validate(block(card)))

    def test_page_routine_card_needs_its_own_client_support(self):
        self.state={'feature':'routines','token':'b'*64,'value':{'revision':'r','items':[]}}
        self.command={'operation':'routine_save','routine':{'id':'','name':'Kettle','instruction':'Below 50?','page':'https://shop.example.com/kettle',
                      'schedule':{'timezone':'UTC','hour':8,'minute':5,'weekdays':[1]}}}
        self.surface['routine_cards']=True
        with self.assertRaises(ValueError):self.prepare()
        self.surface['routine_pages']=True
        self.assertEqual(self.prepare()['card']['params']['command']['routine']['page'],'https://shop.example.com/kettle')
        self.command['routine']['page']='http://shop.example.com/kettle'
        with self.assertRaises(ValueError):self.prepare()

    def test_tag_name_resolves_to_live_id_and_invalid_id_is_not_a_transport_failure(self):
        self.surface['interest_tag_controls'] = True
        tags = [{'id':'real-id','name':'Reading Comprehension'}]
        self.state['value']['profile'] = {'personal': tags}
        command = dict(operation='interest_tag_feed', section='personal', id='missing', enabled=False)
        def bind():
            return asyncio.run(self.session.bind(block({'intent':'app.feature_update','params':{'command':command}})))
        self.assertIsNotNone(self.session.validate(bind()))
        self.assertIsNotNone(self.session.validate('Transport failed. Open the settings screen.'))
        self.assertFalse(self.session.read_error)
        self.session.request = 'Change Feed for Reading Comprehension.'
        self.assertIn('real-id',self.session.validate(bind())['recovery'])
        command['id'] = 'Reading Comprehension'
        card = json.loads(feature_proposals.CARDS.search(bind())[1])
        self.assertEqual(card['params']['command']['id'],'real-id')
        self.assertIsNone(self.session.validate(block(card)))
        tags.append({'id':'another','name':'Reading Comprehension'})
        with self.assertRaises(ValueError):
            asyncio.run(self.session.prepare({'command':json.dumps(command)}))

    def test_daily_time_review_only_changes_hour_in_live_schedule(self):
        schedule = dict(hour=9, enabled=True, timezone='America/Los_Angeles', quiet_start=22,
                        quiet_end=8, review_periods=[{'start':0,'minutes':90}], revision='r', configured=True)
        self.state.update(feature='reminders', value={'schedule':schedule})
        self.session.request = ('Change only my daily goal review time to 10 AM in my current time zone. '
                                'Keep my quiet hours and background review intervals unchanged. Show me the confirmation card first.')
        reply = asyncio.run(self.session.requested_review())
        card = json.loads(feature_proposals.CARDS.search(reply)[1])
        expected = {k:v for k,v in schedule.items() if k not in ('configured','revision')}
        self.assertEqual(card['params']['command'], {'operation':'goal_schedule','settings':dict(expected,hour=10)})
        self.assertEqual(self.reads,[{'feature':'reminders'}])
        self.assertEqual(schedule['hour'],9)
        for changes in ({'review_periods':[{'start':10,'minutes':0}]}, {'hour':23}, {'bad':True}):
            with self.assertRaises(ValueError):
                asyncio.run(self.session.prepare({'command':json.dumps({'operation':'goal_schedule','settings':changes})}))
        self.assertEqual(len(self.session.prepared),1)

    def test_collection_review_reads_library_and_binds_name(self):
        self.state.update(feature='library', value={'folders': [], 'bookmarks': []})
        self.session.request = 'Create a bookmark collection named Reading Notes Review. Show me the confirmation card first.'
        reply = asyncio.run(self.session.requested_review())
        self.assertIsNone(self.session.validate(reply))
        self.assertEqual(self.reads, [{'feature': 'library'}])
        self.assertEqual(self.session.prepared[0]['params'], {
            'context': 'real-device', 'token': 'a'*64,
            'command': {'operation': 'folder_create', 'name': 'Reading Notes Review'}})
        self.assertEqual(self.state['value']['folders'], [])
        self.session.request = "Don't " + self.session.request
        self.assertIsNone(asyncio.run(self.session.requested_review()))

    def test_explicit_feed_review_for_already_off_tag(self):
        self.surface['interest_tag_controls'] = True
        self.session.request='Show me the confirmation card to stop using my personal tag Reading Comprehension for Feed recommendations only.'
        self.state['value']['profile']={'personal':[{'id':'r','name':'Reading Comprehension','feed':False}]}
        original=copy.deepcopy(self.state)
        reply=asyncio.run(self.session.requested_feed_review())
        self.assertIsNone(self.session.validate(reply))
        self.assertEqual(self.session.prepared[0]['params']['command'],
                         dict(operation='interest_tag_feed',section='personal',id='r',enabled=False))
        self.assertEqual(self.state,original)
        self.state['value']['profile']['personal'].append({'id':'s','name':'Reading Comprehension','feed':True})
        self.assertIsNone(asyncio.run(self.session.requested_feed_review()))
        self.session.request="Don't "+self.session.request
        self.assertIsNone(asyncio.run(self.session.requested_feed_review()))

    def test_cannot_inject_context_token_or_actor_as_tool_arguments(self):
        tool=self.session.tools()[0]
        for key in ['context','token','actor']:
            with self.subTest(key=key),self.assertRaises(ValueError):
                tool.validate({'command':json.dumps(self.command),key:'invented'})
        for command in [dict(self.command,token='invented'),dict(self.command,enabled='false'),{'operation':'unknown'}]:
            with self.subTest(command=command),self.assertRaises(ValueError):
                asyncio.run(self.session.prepare({'command':json.dumps(command)}))
        self.assertEqual(self.reads,[])

    def test_fabricated_token_context_command_and_wrong_intent_rejected(self):
        good=self.prepare()['card']
        for key,value in [('token','CONFIRM_INTEREST_DISCOVERY_CHANGE'),('context','foreign'),('command',dict(self.command,enabled=True))]:
            bad=copy.deepcopy(good);bad['params'][key]=value
            self.assertIsNotNone(self.session.validate(block(bad)))
        bad=copy.deepcopy(good);bad['intent']='app.feature_manage'
        self.assertIsNotNone(self.session.validate(block(bad)))
        other=feature_proposals.Session([self.reader],self.surface)
        self.assertIsNotNone(other.validate(block(good)))
        self.assertIsNotNone(self.session.validate(block(good)+'\n'+block(good)))

    def test_malformed_and_missing_cards_do_not_bypass_validation(self):
        self.assertIsNotNone(self.session.validate('```guduu-action\n{"intent":"app.feature_update", BROKEN```'))
        self.assertIsNotNone(self.session.validate('I prepared the card.'))
        self.prepare()
        self.assertIsNotNone(self.session.validate('Here is your confirmation.'))

    def test_unknown_tool_then_invented_card_recovers_through_read(self):
        bad={'intent':'app.feature_manage','params':{'token':'CONFIRM_INTEREST_DISCOVERY_CHANGE','command':self.command}}
        expected={'intent':'app.feature_update','title':'Review settings change','params':{'context':'real-device','token':'a'*64,'command':self.command}}
        replies=['<guduu_action>{"tool":"app.feature_manage","arguments":{}}</guduu_action>',block(bad),
                 '<guduu_action>'+json.dumps({'tool':'prepare_feature_change','arguments':{'command':json.dumps(self.command)}})+'</guduu_action>',block(expected)]
        before=copy.deepcopy(self.state);seen=[]
        reply,usage,trace=asyncio.run(agent_loop.run(scripted(replies,seen),'sys',[],'turn off interest discovery',tools=self.session.tools(),validate_final=self.session.validate))
        self.assertEqual([t['tool'] for t in trace],['unknown','proposal_validation','prepare_feature_change'])
        self.assertEqual(reply,block(expected));self.assertEqual(self.state,before)
        self.assertEqual(len(self.reads),1)
        self.assertIn('UNVERIFIED_FEATURE_PROPOSAL',seen[2][-1]['content'])

    def test_repeated_fabrication_is_bounded_not_delivered(self):
        bad=block({'intent':'app.feature_update','params':{}})
        with self.assertRaisesRegex(RuntimeError,'INVALID_REPLY'):
            asyncio.run(agent_loop.run(scripted([bad]*5,[]),'sys',[],'change settings',tools=self.session.tools(),max_steps=2,validate_final=self.session.validate))
        self.assertEqual(self.reads,[])

    def test_unavailable_state_cannot_produce_card(self):
        self.state['token']='invented'
        with self.assertRaises(ValueError):self.prepare()
        self.assertEqual(self.session.prepared,[])
        self.assertIsNone(self.session.validate('Could not read settings. No changes were made.'))

    def test_missing_capability_or_reader_cannot_prepare(self):
        for surface in [{},dict(self.surface,actions=['app.feature_manage'])]:
            session=feature_proposals.Session([self.reader],surface)
            with self.assertRaises(ValueError):
                asyncio.run(session.prepare({'command':json.dumps(self.command)}))
        self.assertEqual(feature_proposals.Session([],self.surface).tools(),[])
        self.assertEqual(self.reads,[])

    def test_final_card_reads_actual_state_even_when_model_skips_tools(self):
        bad={'intent':'app.feature_manage','title':'Model title',
             'params':{'context':'invented','token':'CONFIRM_INTEREST_DISCOVERY_CHANGE','command':self.command}}
        original=copy.deepcopy(self.state)
        reply=asyncio.run(self.session.bind('Please review.\n'+block(bad)))
        actual=json.loads(feature_proposals.CARDS.search(reply)[1])
        self.assertEqual(actual['intent'],'app.feature_update')
        self.assertEqual(actual['params'],dict(context='real-device',token='a'*64,command=self.command))
        self.assertIsNone(self.session.validate(reply))
        self.assertEqual(self.reads,[{'feature':'interests'}])
        self.assertEqual(self.state,original)
        self.assertEqual(asyncio.run(self.session.bind(reply)),reply)
        self.assertEqual(len(self.reads),1)

    def test_final_binding_refuses_invalid_commands_and_multiple_cards(self):
        for command in [dict(self.command,enabled='false'),{'operation':'shell'},dict(self.command,actor='foreign')]:
            bad=block({'intent':'app.feature_update','params':{'command':command}})
            self.assertEqual(asyncio.run(self.session.bind(bad)),bad)
            self.assertIsNotNone(self.session.validate(bad))
        bad=block({'intent':'app.feature_update','params':{'command':self.command}})
        self.assertEqual(asyncio.run(self.session.bind(bad+bad)),bad+bad)
        self.assertEqual(self.reads,[])

    def test_final_binding_without_reader_or_capability_never_creates_card(self):
        bad=block({'intent':'app.feature_update','params':{'command':self.command}})
        other=feature_proposals.Session([],self.surface)
        self.assertEqual(asyncio.run(other.bind(bad)),bad)
        self.assertIsNotNone(other.validate(bad))
        self.assertEqual(self.reads,[])

    def test_runtime_uses_feature_and_idea_validation(self):
        source=(Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py').read_text()
        self.assertIn('feature_session.validate(reply) or idea_session.validate(reply)',source)
        self.assertIn('validate_final=validate_reply',source)
        self.assertIn('else await feature_session.bind(reply)',source)
        self.assertIn('error = validate_proposals(reply)',source)
        self.assertIsNone(self.session.validate('An ordinary reply.'))


class IntegratedFinalValidation(unittest.TestCase):
    def test_feature_errors_and_research_evidence_both_reach_final_gate(self):
        import ast
        source = (Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py').read_text()
        node = next(node for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.FunctionDef) and node.name == 'validate_reply')
        seen = []
        scope = {'validate_proposals': lambda reply: 'feature-error' if reply == 'bad' else None,
                 'research': True,
                 'settings': {'_research_validate': lambda reply: seen.append(reply) or 'research-error'}}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'runtime.py', 'exec'), scope)
        validate = scope['validate_reply']
        self.assertEqual(validate('bad'), 'feature-error')
        self.assertEqual(seen, [])
        self.assertEqual(validate('good'), 'research-error')
        self.assertEqual(seen, ['good'])
        scope['research'] = False
        self.assertIsNone(validate('ordinary'))
        self.assertEqual(seen, ['good'])
