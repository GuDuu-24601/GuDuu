# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch
from guduu_personal.channel import main_chat_send as chat


class GoalRouting(unittest.TestCase):
    def test_explicit_goal_work_cannot_finish_as_plain_chat(self):
        from guduu_personal.channel import main_chat_send
        for text in ('Create and save a new read-only goal titled June.',
                     'Create the goal from the draft above now', '建立這個目標',
                     'Please revise the current goal', 'この目標を作成', '이 목표 만들기'):
            with self.subTest(text=text):
                self.assertTrue(main_chat_send.requires_goal_workflow(text))
        for text in ('What is a goal?', 'Save time by setting goals', 'Explain the plan', 'Hello'):
            self.assertFalse(main_chat_send.requires_goal_workflow(text))

class PrivateGoalEntry(unittest.TestCase):
    import test_sessions as fixture
    state = fixture.Sessions.state
    call = fixture.Sessions.call
    post = fixture.Sessions.post

    def setUp(self):
        # The phrase route now runs only with Main AI tools off; test_main_ai_tools covers the default.
        self.fixture.Sessions.setUp(self)
        self.enterContext(patch.dict('os.environ', {'PERSONAL_MAIN_AI_TOOLS': 'off'}))

    def test_real_send_entry_calls_planner_for_create_goal(self):
        service = self.fixture.service
        state = self.state()
        text = 'Create and save a new read-only goal titled Spring.'
        async def generate(*args,**kwargs):
            return 'Planning result unavailable.', {}
        # A missing routing hint must still allow the bounded planner to run.
        route = None
        with patch.object(service.privacy_tasks,'enabled',return_value=True), patch.object(
                service.main_chat_send,'answer') as shortcut, patch.object(
                service.conversation_judgment,'choose',return_value=route), patch.object(
                service.goal_planning,'plan',return_value=None) as planner, patch.object(service,'generate',generate):
            response=self.post('send',state,thread=state['thread'],id='c'*32,text=text,consent=True,send_scope='private_context')
            self.assertEqual(response.status_code,200)
            shortcut.assert_not_called()
            planner.assert_called_once()
            self.assertEqual(response.get_json()["turns"][0]["status"],"succeeded")

    def test_goal_revision_never_dispatches_memory_index_maintenance(self):
        service = self.fixture.service
        state = self.state()
        async def generate(*args,**kwargs):return 'Plan needs review.', {}
        with patch.object(service.privacy_tasks,'enabled',return_value=True), patch.object(
                service.privacy_pairing,'required',return_value=True), patch.object(
                service.confirmed_memory_index,'enabled',return_value=True), patch.object(
                service.confirmed_memory_index,'retrieve') as index, patch.object(
                service.conversation_judgment,'choose',return_value=None), patch.object(
                service.goal_planning,'plan',return_value=None), patch.object(service,'generate',generate):
            response=self.post('send',state,thread=state['thread'],id='c'*32,
                               text='Replan this goal and preserve the verified steps.',consent=True)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.get_json()['turns'][0]['status'],'succeeded')
            index.assert_not_called()

class MainChatSendTests(unittest.TestCase):
    def test_visible_history_excludes_enriched_turns_and_internal_fields(self):
        turns = [{'text':'first','reply':'answer','private_settings':'secret'}]
        for field in ('attachments','memory_refs','association_receipt','connection_task','generated_file','native_action_receipt'):
            turns.append({'text':'private','reply':'hidden',field:['context']})
        self.assertEqual([m['content'] for m in chat.visible_messages(turns,'latest')],
                         [chat.PROMPT,'first','answer','latest'])

    def test_authority_cannot_follow_a_different_payload_target_model_or_task(self):
        messages=chat.visible_messages([], 'hello')
        payload=dict(model='ticket',messages=messages,max_tokens=256,stream=False)
        token=chat._active.set(('platform','ticket',chat.message_digest(messages),'owner','turn','approval'))
        try:
            with patch.object(chat.privacy_boundary,'platform_route',return_value=('platform','model','bound')):
                self.assertTrue(chat.matches('platform',payload))
                self.assertTrue(chat.matches('platform',{**payload,'max_tokens':64}))
                self.assertFalse(chat.matches('connector',payload))
                for change in ({'model':'other'}, {'stream':True}, {'tools':[]}, {'messages':messages+[{'role':'user','content':'other chat'}]}):
                    self.assertFalse(chat.matches('platform',{**payload,**change}))
                messages[-1]['content']='mutated'
                self.assertFalse(chat.matches('platform',payload))
                self.assertIsNone(chat.device_approval('other','turn'))
                self.assertIsNone(chat.device_approval('owner','other'))
        finally:
            chat._active.reset(token)
        self.assertFalse(chat.matches('platform',payload))
        self.assertIsNone(chat.device_approval('owner','turn'))
