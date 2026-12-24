# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""P0 regression checks through the real handler; no live model or connector calls."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

import test_sessions as fixture
from guduu_personal.context import conversation_judgment as judgment
import judgment_schema
from guduu_personal.context import history_continuity
from guduu_personal.memory import natural_memory
from guduu_personal.goals import goal_followup
from guduu_personal.goals import idea_board

service = fixture.service
ROUTE = dict(intent='reply', task_type='reasoning', difficulty='complex', web_search=True, connection='google_status')


class JudgmentResilience(unittest.TestCase):
    def choose(self, value, finish='stop', **kwargs):
        response = Mock(status_code=200)
        raw = value if isinstance(value, str) else json.dumps(value)
        body = {'choices': [{'finish_reason': finish, 'message': {'content': raw}}], 'usage': {'total_tokens': 42}}
        response.content = json.dumps(body).encode()
        response.json.return_value = body
        with patch.object(judgment.usage_transport, 'post', return_value=response) as post:
            result = judgment.choose({}, 'Plan a project', [], **kwargs)
            self.assertEqual(post.call_count, 1)
            return result, post.call_args.kwargs

    def test_bad_optional_query_does_not_erase_route_or_connection(self):
        result, _ = self.choose({**ROUTE, 'history_queries': ['a'] * 4})
        self.assertEqual(result, ROUTE)

    def test_bad_goal_shape_does_not_erase_valid_route(self):
        for bad in ({'action': 'create'}, [], {'action': []}):
            with self.subTest(goal=bad):
                result, _ = self.choose({**ROUTE, 'goal': bad, 'goal_result': 'a' * 32})
                self.assertEqual(result, ROUTE)

    def test_bad_core_and_unknown_keys_remain_rejected(self):
        for value in ({**ROUTE, 'intent': 'send_payment'}, {**ROUTE, 'difficulty': []}, {**ROUTE, 'tools': ['send']}):
            self.assertIsNone(self.choose(value)[0])

    def test_invalid_optional_connection_cannot_activate_read(self):
        result, _ = self.choose({**ROUTE, 'connection': 'slack_write', 'web_search': 'true'})
        self.assertNotIn('connection', result)
        self.assertNotIn('web_search', result)
        self.assertEqual(result['difficulty'], 'complex')

    def test_truncated_plan_retains_complete_route_and_drops_all_actions(self):
        raw = json.dumps(ROUTE)[:-1] + ', "goal": {"action":"create", "steps":['
        result, _ = self.choose(raw, finish='length', goals=[])
        self.assertEqual(result, ROUTE)

    def test_duplicate_truncated_route_is_rejected(self):
        raw = json.dumps(ROUTE)[:-1] + ', "intent":"task_execution", "goal": {'
        self.assertIsNone(self.choose(raw, finish='length')[0])

    def test_truncated_core_or_wrong_finish_is_not_salvaged(self):
        for raw in ('{"intent":"reply","task_type":"reasoning","difficulty":"com', '{"intent":"reply"'):
            self.assertIsNone(self.choose(raw, finish='length')[0])
        self.assertIsNone(self.choose(ROUTE, finish='content_filter')[0])

    def test_long_plan_has_larger_bound_and_usage_is_observed_once(self):
        goal = dict(action='create', id='', revision='', title='Project', evidence='Plan', next_step='',
                    completion_criteria='Reviewed', steps=[dict(title='Step '+str(i), criteria='Review output '+str(i), owner='user', depends_on=list(range(i))) for i in range(20)])
        self.assertTrue(goal_followup.valid(goal))
        usage, titles, reactions = [], [], []
        result, request = self.choose({**ROUTE, 'goal': goal, 'conversation_title': 'Project', 'message_reaction': '👍'},
                                     goals=[], observe_usage=usage.append, observe_title=titles.append, observe_reaction=reactions.append)
        self.assertEqual(result['goal'], goal)
        self.assertEqual(request['max_tokens'], 8192)
        self.assertEqual(usage, [{'total_tokens': 42}])
        self.assertEqual(titles, ['Project']); self.assertEqual(reactions, ['👍'])
        self.assertNotIn('exactly intent, task_type, difficulty.', request['messages'][0]['content'])

    def test_free_cap_and_unknown_checkpoint_do_not_retry(self):
        import httpx
        from guduu_personal.billing import usage_transport
        calls = []
        class Meter:
            def post(self, client, url, *, headers, payload, **kwargs):
                calls.append(payload['max_tokens'])
                raw = json.dumps(ROUTE)[:-1] + ', "goal": {'
                return httpx.Response(200, json={'choices':[{'finish_reason':'length','message':{'content':raw}}]})
        settings = dict(model='test',endpoint='https://test.invalid',key='test',_meter=Meter(),_free_output_limit=1024)
        with patch.object(usage_transport.task_budget,'checkpoint',return_value=None):
            self.assertEqual(judgment.choose(settings,'Plan',[],goals=[]),ROUTE)
        self.assertEqual(calls,[1024])
        with patch.object(usage_transport.task_budget,'checkpoint',return_value={'uncertain':True}):
            self.assertIsNone(judgment.choose(settings,'Plan',[],goals=[]))
        self.assertEqual(calls,[1024])

    def test_truncation_never_observes_title_or_reaction(self):
        titles, reactions = [], []
        self.choose({**ROUTE, 'message_reaction': '👍'}, finish='length', observe_title=titles.append, observe_reaction=reactions.append)
        self.assertEqual((titles, reactions), ([], []))


class ChatP0(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state
    post = fixture.Sessions.post

    def setUp(self):
        fixture.Sessions.setUp(self)
        with service.database() as c:
            for table in ('personal_ideas', 'personal_associations', 'deleted_conversations'):
                c.execute('DELETE FROM '+table)
        self.state()
        self.counter = 100

    def send(self, text, reply='Answer', mutate=None, choice=None):
        state = self.state(); self.counter += 1; captured = []
        async def generate(settings, history, *args, **kwargs):
            captured.append(copy.deepcopy(history))
            if mutate:
                with service.database() as c: mutate(c)
            return reply, {}
        with patch.object(service, 'generate', generate), patch.object(service.conversation_judgment, 'choose', return_value=choice or judgment.fallback()):
            response = self.call(dict(action='send', revision=state['revision'], thread=state['thread'], id=f'{self.counter:032x}', text=text, consent=True))
        self.assertEqual(response.status_code, 200, response.get_json())
        row = next(t for t in response.get_json()['turns'] if t['id']==f'{self.counter:032x}')
        return row, captured

    def create_goal(self):
        thread=self.state()['thread']
        with service.database() as c:
            decision = dict(action='create', id='', revision='', title='Project', evidence='Build project', next_step='', completion_criteria='Reviewed',
                            steps=[dict(title='Review', criteria='Reviewed', owner='user', depends_on=[])])
            return goal_followup.apply(service, c, 'one', thread, 'origin', 'Build project', decision)

    def change_goal(self, c, identifier, change):
        row = c.execute('SELECT * FROM personal_ideas WHERE actor=? AND id=?', ('one', identifier)).fetchone()
        value = service.unseal('one', idea_board.KIND+identifier, row['document'])
        change(value['goal'])
        goal_followup.save(service, c, 'one', value)

    def test_worker_progress_keeps_reply_and_blocks_stale_goal_update(self):
        identifier = self.create_goal()
        with service.database() as c: goal = goal_followup.context(service,c,'one','')[0]
        decision = dict(action='progress', id=identifier, revision=goal['revision'], title=goal['title'], evidence='Discuss project', next_step='', blocker='stale blocker')
        def mutate(c):
            self.change_goal(c, identifier, lambda g: g.update(last_progress='Worker verified', blocker='new blocker'))
        row, _ = self.send('Discuss project', mutate=mutate, choice={**judgment.fallback(), 'goal': decision})
        self.assertEqual(row['status'], 'succeeded')
        self.assertIn('Goal progress changed', row['reply'])
        self.assertIsNone(row['goal_receipt'])
        with service.database() as c:
            current = goal_followup.context(service,c,'one','')[0]
            self.assertEqual(current['blocker'], 'new blocker')
            self.assertEqual(current['last_progress'], 'Worker verified')

    def test_worker_completion_keeps_snapshot_reply(self):
        identifier = self.create_goal()
        def mutate(c):
            def advance(g):
                g['status'] = 'completed'; g['milestones'][0]['completed'] = True
            self.change_goal(c, identifier, advance)
        row, _ = self.send('Explain project', mutate=mutate)
        self.assertEqual(row['status'], 'succeeded')
        self.assertIn('request-start snapshot', row['reply'])

    def test_paused_goal_keeps_reply_without_resuming(self):
        identifier = self.create_goal()
        row, _ = self.send('Explain project', mutate=lambda c: self.change_goal(c, identifier, lambda g: g.update(status='paused')))
        self.assertEqual(row['status'], 'succeeded')
        with service.database() as c:
            self.assertEqual(goal_followup.context(service,c,'one','')[0]['status'], 'paused')

    def test_goal_source_deletion_still_discards_reply(self):
        identifier = self.create_goal()
        with service.database() as c:
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)', ('one','origin','past','succeeded',1,
                service.seal('one','origin',dict(text='Build project',reply='Old',model='test'))))
        def mutate(c):
            c.execute('INSERT INTO deleted_conversations VALUES(?,?,?)',('one','past',2))
        row, _ = self.send('Explain project', mutate=mutate)
        self.assertEqual(row['status'], 'discarded')
        self.assertIsNone(row['reply'])

    def test_deleted_goal_still_discards_reply(self):
        identifier = self.create_goal()
        row, _ = self.send('Explain project', mutate=lambda c: c.execute('DELETE FROM personal_ideas WHERE actor=? AND id=?', ('one', identifier)))
        self.assertEqual(row['status'], 'discarded'); self.assertIsNone(row['reply'])

    def test_changed_goal_content_still_discards_reply(self):
        identifier = self.create_goal()
        row, _ = self.send('Explain project', mutate=lambda c: self.change_goal(c, identifier, lambda g: g.update(title='Corrected private subject')))
        self.assertEqual(row['status'], 'discarded')

    def test_legacy_additive_memory_preserves_multiple_turns(self):
        self.send('We are comparing project options')
        self.send('I like green tea', 'Answer<guduu_memory_suggestions>["I like green tea"]</guduu_memory_suggestions>')
        self.send('I enjoy sailing', 'Answer<guduu_memory_suggestions>["I enjoy sailing"]</guduu_memory_suggestions>')
        row, histories = self.send('Continue the comparison')
        self.assertEqual(row['status'], 'succeeded')
        text = json.dumps(histories)
        self.assertIn('comparing project options', text)
        self.assertIn('I like green tea', text)
        self.assertIn('I enjoy sailing', text)

    def test_external_memory_change_does_not_bridge_history(self):
        self.send('Old private topic')
        with service.database() as c:
            a = service.account(c,'one')
            service.memory.mutate(a,'memory_save',dict(id='b'*32,content='External fact',enabled=True))
            service.save(c,'one',a)
        _, histories = self.send('What next?')
        self.assertEqual(histories, [[]])

    def test_forget_after_addition_does_not_bridge_history(self):
        self.send('remember: I like green tea','Answer<guduu_memory_suggestions>["I like green tea"]</guduu_memory_suggestions>')
        with service.database() as c:
            a = service.account(c,'one'); identifier=a['memories'][0]['id']
            service.memory.mutate(a,'memory_delete',{'id':identifier});service.save(c,'one',a)
        _, histories = self.send('What next?')
        self.assertEqual(histories, [[]])

    def natural_plan(self, text, key='drink'):
        return dict(rule=None,kind='upsert',facts=[dict(key=key,content=text,evidence=text,replace=[],preference=False,restore=False)],forget=[],question='')

    def test_natural_addition_preserves_current_and_later_history(self):
        none = dict(rule=None,kind='none',facts=[],forget=[],question='')
        with patch.object(natural_memory,'enabled',return_value=True), patch.object(natural_memory,'Hindsight'), patch.object(natural_memory,'analyze',side_effect=[(copy.deepcopy(none),0),(self.natural_plan('I like tea'),0),(copy.deepcopy(none),0)]):
            self.send('Compare these project options')
            row, histories = self.send('I like tea')
            self.assertEqual(row['status'],'succeeded')
            self.assertIn('project options', json.dumps(histories))
            _, histories = self.send('Continue the comparison')
            self.assertIn('project options',json.dumps(histories))
            self.assertIn('I like tea',json.dumps(histories))

    def test_natural_replacement_clears_current_history(self):
        with patch.object(natural_memory,'enabled',return_value=True), patch.object(natural_memory,'Hindsight'), patch.object(natural_memory,'analyze',side_effect=[(self.natural_plan('I like tea'),0),(self.natural_plan('I like coffee'),0)]):
            self.send('I like tea')
            row, histories = self.send('I like coffee')
            self.assertEqual(row['status'],'succeeded')
            self.assertEqual(histories,[[]])


class ContinuityBoundary(unittest.TestCase):
    def test_thread_scoped_and_no_cross_revision_gap(self):
        before = dict(memory_revision=1,memories=[])
        after = dict(memory_revision=2,memories=[dict(id='a',content='tea')])
        self.assertTrue(history_continuity.record(after,before,'thread-a','turn-a'))
        self.assertTrue(history_continuity.compatible({'memory_revision':1},after,'thread-a'))
        self.assertFalse(history_continuity.compatible({'memory_revision':1},after,'thread-b'))
        after['memory_revision']=3
        self.assertFalse(history_continuity.compatible({'memory_revision':1},after,'thread-a'))

    def test_replacement_or_rules_change_is_not_additive(self):
        before=dict(memory_revision=1,memories=[dict(id='a',content='tea')])
        after=dict(memory_revision=2,memories=[dict(id='a',content='coffee'),dict(id='b',content='sailing')])
        self.assertFalse(history_continuity.record(after,before,'thread','turn'))
        after['memories'][0]['content']='tea'; after['rules_revision']=1
        self.assertFalse(history_continuity.record(after,before,'thread','turn'))
