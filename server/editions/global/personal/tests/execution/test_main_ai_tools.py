# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real send route, loop and settlement with a scripted model: Main AI picks the tools, the server saves."""
import hashlib
import hmac
import json
import os
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import test_sessions as fixture
from guduu_personal.catalog import skill_discovery, skills
from guduu_personal.context import private_chat_context
from guduu_personal.execution import main_ai_tools
from guduu_personal.goals import goal_followup, private_task_routing
from guduu_personal.models import runtime

service = fixture.service
GOAL_TEXT = '我想三個月內學會英語，幫我定個計劃並跟進'


def action(tool, **arguments):
    return '<guduu_action>' + json.dumps({'tool': tool, 'arguments': arguments}, ensure_ascii=False) + '</guduu_action>'


def goal(evidence=GOAL_TEXT, **changes):
    return {'action': 'create', 'id': '', 'revision': '', 'title': '三個月學會英語', 'evidence': evidence, 'next_step': '每天背單詞',
            'completion_criteria': '能完成十分鐘英語對話',
            'steps': [{'title': '每天背單詞', 'criteria': '連續三十天', 'owner': 'user', 'depends_on': []}], **changes}


class MainAITools(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state

    def setUp(self):
        fixture.Sessions.setUp(self)
        with service.database() as c:
            for table in ('personal_ideas', 'personal_associations'):
                c.execute('DELETE FROM ' + table)
        # Production sets nothing, so every test here runs with the default.
        self.enterContext(patch.dict(os.environ))
        os.environ.pop('PERSONAL_MAIN_AI_TOOLS', None)
        self.config = {'endpoint': 'https://fixture.invalid/v1', 'key': 'fixture', 'model': 'fixture',
                       '_optional_dispatch': ('tools',), '_step_settings': lambda: {}}
        self.enterContext(patch.object(service, 'model_settings', lambda *a, **k: dict(self.config)))
        self.planner = self.enterContext(patch.object(service.goal_planning, 'plan', return_value={'goal': goal()}))
        self.selector = self.enterContext(patch.object(skill_discovery, 'choose', side_effect=AssertionError('skill selector')))
        self.prompts = []

    def send(self, text, replies, judgment=None, status='succeeded', **extra):
        """replies: what the model says at each step; the test fails if it is asked more often."""
        script = iter(replies)

        async def ask(llm, messages, **kwargs):
            self.prompts.append([m.model_dump() if hasattr(m, 'model_dump') else vars(m) for m in messages])
            return runtime.LLMResponse(content=next(script), usage={}, finish_reason='stop')
        state = self.state()
        identity = uuid.uuid4().hex
        choice = {**service.conversation_judgment.fallback(), **(judgment or {})}
        with patch.object(service.conversation_judgment, 'choose', return_value=choice), \
                patch.object(runtime.SingleCall, 'ask', ask):
            response = self.call(dict(action='send', revision=state['revision'], thread=state['thread'], id=identity,
                                      text=text, consent=True, **extra))
        self.assertEqual(response.status_code, 200, response.json)
        row = next(t for t in response.json['turns'] if t['id'] == identity)
        self.assertEqual(row['status'], status, row)
        self.assertEqual(list(script), [], 'unused model replies')
        return row

    def saved(self, actor='one'):
        with service.database() as c:
            return [v for _, v in goal_followup.rows(service, c, actor)]

    def tool_results(self):
        return [m['content'] for m in self.prompts[-1] if m['role'] == 'user' and m['content'].startswith('<guduu_tool_result>')]

    # Goals

    def test_goal_is_planned_only_when_the_model_calls_the_tool(self):
        row = self.send(GOAL_TEXT, [action('prepare_goal')], {'needs_planning': True})
        self.planner.assert_called_once()
        self.assertEqual([v['goal']['title'] for v in self.saved()], ['三個月學會英語'])
        # Settlement reports the saved state; no second model call writes text that is thrown away.
        self.assertIn('目標已儲存並核對', row['reply'])
        self.assertEqual(len(self.prompts), 1)

    def test_goal_words_alone_save_nothing(self):
        for text in ('創建目標的功能在哪裡', 'create a goal is what my book says, what does it mean?', '請保存目標這四個字怎麼翻譯'):
            row = self.send(text, ['這是回答。'], {'needs_planning': True})
            self.assertEqual(row['reply'], '這是回答。')
        self.planner.assert_not_called()
        self.assertEqual(self.saved(), [])

    def test_goal_evidence_must_come_from_the_owner(self):
        self.planner.return_value = {'goal': goal(evidence='從未說過的話')}
        row = self.send(GOAL_TEXT, [action('prepare_goal')])
        self.assertEqual(self.saved(), [])
        self.assertIn('目標尚未儲存', row['reply'])

    def test_missing_plan_returns_to_the_model_instead_of_claiming_success(self):
        self.planner.return_value = None
        row = self.send(GOAL_TEXT, [action('prepare_goal'), '還沒有保存。你想學到什麼程度？'])
        self.assertEqual(row['reply'], '還沒有保存。你想學到什麼程度？')
        self.assertIn('"not_prepared"', self.tool_results()[0])
        self.assertEqual(self.saved(), [])

    def test_second_change_in_one_reply_is_refused(self):
        self.planner.return_value = None
        self.send(GOAL_TEXT, [action('prepare_skill_draft', name='學習法', description='學語言', content='每天練習'),
                              action('prepare_goal'), '草稿好了。'])
        self.planner.assert_not_called()
        self.assertIn('ONE_CHANGE_PER_REPLY', self.tool_results()[-1])

    def test_possible_older_goal_still_needs_the_association_answer(self):
        candidate = dict(id='goal:x', kind='goal', relation='possible', turn='t', revision='r', title='Old', criteria='', original='')
        session = object.__new__(main_ai_tools.Session)
        session.doc, session.text, session.reply, session.save = {}, GOAL_TEXT, None, lambda **k: None
        session.context = SimpleNamespace(association_candidates=[candidate])
        payload = session.decided('prepare_goal', {'goal': goal()})
        self.assertIn('association marker', payload['next'])
        self.assertIsNone(session.final())

    # Ideas

    def test_idea_is_saved_without_a_planner_call(self):
        text = '我有個點子：做一個幫老人讀藥盒說明的小工具'
        row = self.send(text, [action('prepare_idea', text='讀藥盒\n幫老人讀藥盒說明的小工具', evidence='做一個幫老人讀藥盒說明的小工具')])
        self.planner.assert_not_called()
        self.assertEqual([v['text'] for v in self.saved()], ['讀藥盒\n幫老人讀藥盒說明的小工具'])
        self.assertIn('已記下這個點子', row['reply'])

    def test_invented_idea_is_refused(self):
        row = self.send('今天天氣不錯', [action('prepare_idea', text='賣傘', evidence='我要賣傘'), '是啊，天氣很好。'])
        self.assertEqual((self.saved(), row['reply']), ([], '是啊，天氣很好。'))
        self.assertIn('EVIDENCE_NOT_IN_LATEST_MESSAGE', self.tool_results()[0])

    # Tasks

    def test_task_proposes_a_channel_and_starts_nothing(self):
        route = dict(kind='new', room=None, name='競品調研', reason='建議新建頻道「競品調研」。', text='調研', followup=False,
                     id='f' * 32, state='proposed')
        with patch.object(private_task_routing, 'choose', return_value=route) as choose, \
                patch.object(private_task_routing, 'create') as create:
            row = self.send('幫我持續調研競品並每週整理', [action('prepare_task')], {'intent': 'task_execution'})
        choose.assert_called_once()
        create.assert_not_called()
        self.assertEqual((row['reply'], row['task_route']['name']), ('建議新建頻道「競品調研」。', '競品調研'))

    def test_model_may_answer_although_routing_advice_said_task(self):
        with patch.object(private_task_routing, 'choose') as choose:
            row = self.send('任務頻道是什麼意思？', ['就是專門放一件事的頻道。'], {'intent': 'task_execution'})
        choose.assert_not_called()
        self.assertIsNone(row['task_route'])

    def test_failed_task_routing_is_reported_without_a_channel(self):
        with patch.object(private_task_routing, 'choose', side_effect=ValueError('x')):
            row = self.send('幫我持續調研競品', [action('prepare_task')])
        self.assertEqual(row['task_route']['state'], 'unavailable')
        self.assertIn('沒有創建頻道', row['reply'])

    # Skills

    def add_skill(self, **changes):
        with service.database() as c:
            a = service.account(c, 'one')
            skills.mutate(a, dict(action='skill_save', revision=a['revision'], id='', name='周報寫法', description='寫周報時使用',
                                  content='先寫結果，再寫問題。', enabled=True, **changes))
            service.save(c, 'one', a)
            return a['skills'][0]['id']

    def test_skill_is_listed_briefly_and_read_on_demand(self):
        identifier = self.add_skill()
        row = self.send('幫我寫周報：本週完成登錄頁', [action('skill_use', id=identifier), '本週結果：登錄頁完成。'], {'intent': 'skill'})
        self.assertIn('周報寫法', self.prompts[0][0]['content'])
        self.assertNotIn('先寫結果，再寫問題。', self.prompts[0][0]['content'])
        self.assertIn('先寫結果，再寫問題。', self.tool_results()[0])
        self.assertIn('周報寫法', row['skill_receipt'])
        self.selector.assert_not_called()

    def test_disabled_missing_and_report_skills_are_not_offered(self):
        with service.database() as c:
            a = service.account(c, 'one')
        catalog = [dict(id=i, name=i, description='d', content='steps', enabled=e, missing=m)
                   for i, e, m in (('ok', True, []), ('off', False, []), ('gap', True, ['x']), ('daily-briefing', True, []))]
        with patch.object(skills, 'catalog', return_value=catalog):
            self.assertEqual([v['id'] for v in main_ai_tools.usable_skills(a)], ['ok'])
            self.assertEqual(main_ai_tools.usable_skills({**a, 'skill_auto': False}), [])

    def test_long_skill_arrives_whole_in_parts(self):
        content = ''.join(f'第{i}步\n"引用"' for i in range(1500))
        session = object.__new__(main_ai_tools.Session)
        session.skills, session.doc, session.save = [dict(id='s', name='長', content=content)], {}, lambda **k: None
        parts, offset = [], '0'
        while offset:
            page = session.skill({'id': 's', 'offset': offset})
            self.assertLess(len(json.dumps({'tool': 'skill_use', 'result': page}, ensure_ascii=False)), 6000)
            parts.append(page['method'])
            offset = page['next_offset']
        self.assertEqual(''.join(parts), content)

    def test_skill_draft_waits_for_the_owner(self):
        row = self.send('把這個方法存成技能，順便給個例子', [
            action('prepare_skill_draft', name='提問法', description='做用戶訪談', content='先問事實，再問感受。'), '例子：先問上次什麼時候用。'])
        self.assertEqual(self.draft()['name'], '提問法')
        self.assertIn('例子：先問上次什麼時候用。', row['reply'])
        self.assertIn('尚未啟用', row['reply'])
        with service.database() as c:
            self.assertEqual(service.account(c, 'one').get('skills', []), [])
        # A waiting draft is never overwritten.
        self.send('再存一個技能', [action('prepare_skill_draft', name='另一個', description='d', content='c'), '請先處理上一份草稿。'])
        self.assertIn('DRAFT_WAITING', self.tool_results()[-1])
        self.assertEqual(self.draft()['name'], '提問法')

    def draft(self):
        with service.database() as c:
            return service.account(c, 'one')['skill_draft']

    def test_skill_search_sends_only_a_category(self):
        with patch.object(skill_discovery, 'search', return_value=[{'repository': 'a/b', 'status': 'needs_review'}]) as search:
            self.send('有沒有寫簡歷的技能', [action('skill_search', category='resume'), '找到一個來源，請到設置查看。'])
        search.assert_called_once_with('resume')
        self.assertIn('a/b', self.tool_results()[0])

    # Boundaries

    def test_planning_advice_alone_spends_no_planner_call(self):
        self.send('你好', ['你好！'], {'needs_planning': True})
        self.planner.assert_not_called()

    def test_accounts_without_the_switch_keep_the_previous_path(self):
        for value in ('', 'off', '@other:test.invalid', 'one'):
            with patch.dict(os.environ, {'PERSONAL_MAIN_AI_TOOLS': value}):
                self.assertFalse(main_ai_tools.enabled(service, 'one'))
        with patch.dict(os.environ, {'PERSONAL_MAIN_AI_TOOLS': 'off'}):
            self.planner.return_value = None
            self.send('隨便聊聊', ['好的。'], {'needs_planning': True})
            self.planner.assert_called_once()
        self.assertNotIn('prepare_goal', self.prompts[0][0]['content'])

    def test_every_account_is_on_by_default(self):
        self.assertTrue(main_ai_tools.enabled(service, 'one'))
        self.assertTrue(main_ai_tools.enabled(service, 'two'))

    def test_switch_names_one_account(self):
        user = '@owner:' + service.SERVER
        actor = hmac.new(service.KEY, ('personal-v1:' + service.SERVER + ':' + user).encode(), hashlib.sha256).hexdigest()
        with patch.dict(os.environ, {'PERSONAL_MAIN_AI_TOOLS': user}):
            self.assertTrue(main_ai_tools.enabled(service, actor))
            self.assertFalse(main_ai_tools.enabled(service, 'one'))

    def test_turn_without_tools_keeps_the_previous_planner(self):
        self.config.pop('_step_settings')
        self.planner.return_value = None
        self.send('隨便聊聊', ['好的。'], {'needs_planning': True})
        self.planner.assert_called_once()

    def test_resumed_turn_reuses_the_stored_decision(self):
        session = object.__new__(main_ai_tools.Session)
        session.reply, session.doc = None, {'main_ai_prepared': {'tool': 'prepare_goal', 'payload': {'state': 'prepared'}, 'reply': 'r'}}
        self.assertEqual((session.goal({}), session.final()), ({'state': 'prepared'}, 'r'))
        self.planner.assert_not_called()

    def test_cross_service_plan_review_keeps_its_fixed_route(self):
        text = 'Plan a read-only goal: review unread Gmail and Dropbox root, then save one report. Show the plan for approval.'
        self.assertTrue(main_ai_tools.reviewed_plan_only(service, 'one', text))
        self.assertFalse(main_ai_tools.reviewed_plan_only(service, 'one', 'create a goal to run 5 km'))

    def test_phone_send_tells_the_first_answer_about_the_tools(self):
        seen = []

        def answer(settings, messages, *rest):
            seen.append(messages[0]['content'])
            return None
        self.config['_optional_dispatch'] = ('tools', 'plain_chat')
        with patch.object(service.privacy_tasks, 'enabled', return_value=True), \
                patch.object(service.main_chat_send, 'answer', side_effect=answer):
            self.send(GOAL_TEXT, [action('prepare_goal')], send_scope='private_context')
        self.assertEqual(seen, [private_chat_context.TOOLS_PROMPT])
        self.assertEqual(len(self.saved()), 1)


if __name__ == '__main__':
    unittest.main()
