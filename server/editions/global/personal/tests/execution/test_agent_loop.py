# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline tests for the bounded personal agent loop and its gateway constraints."""
import asyncio
import json
import unittest
from types import SimpleNamespace

from guduu_personal.execution import agent_loop
from guduu_personal.catalog import personal_tools


def gateway_check(messages):
    """Mirror of platform_gateway.complete_response message rules."""
    assert 2 <= len(messages) <= 22, len(messages)
    assert messages[0]['role'] == 'system' and messages[-1]['role'] == 'user'
    for i, row in enumerate(messages):
        expected = 'system' if i == 0 else ('user' if i % 2 else 'assistant')
        assert row['role'] == expected, (i, row['role'])
        if type(row['content']) is str:
            assert len(row['content']) <= 32000


def scripted(replies, seen):
    replies = list(replies)

    async def step(messages):
        gateway_check(messages)
        seen.append(messages)
        return replies.pop(0), {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}
    return step


TOOLS = personal_tools.build({'memories': [{'id': 'm1', 'content': '我女兒叫小滿，喜歡畫畫'},
                                           {'id': 'm2', 'content': 'prefers green tea in the morning'}]},
                             clock=lambda: 1764547200)


class LoopTests(unittest.TestCase):
    def test_public_research_preserves_article_steps_after_recovery_and_two_searches(self):
        executed=[]
        def search(args):
            executed.append(args['query'])
            return {'candidates':[] if len(executed)==1 else [{'source_ref':'refA'},{'source_ref':'refB'}]}
        def read(args):
            executed.append(args['source_ref'])
            return {'status':'read','paragraphs':[{'id':'P1','text':'Verified original'}]}
        tool=agent_loop.Tool
        tools=[tool('public_source_search','Search',{'query':{'description':'query','required':True}},search),
               tool('public_page_read','Read',{'source_ref':{'description':'reference','required':True}},read)]
        def action(key,name,args,extra=''):
            return '<guduu_action>'+json.dumps({key:name,'arguments':args})+extra+'</guduu_action>'
        replies=[action('name','public_source_search',{'query':'invalid'},' pupil'),
                 action('name','public_source_search',{'query':'primary'}),
                 action('tool','public_source_search',{'query':'alternate'}),
                 action('tool','public_source_search',{'query':'excess'}),
                 'Search complete.',action('name','public_page_read',{'source_ref':'refA'}),
                 action('tool','public_page_read',{'source_ref':'refB'}),'Report with both passages.']
        seen=[]
        result,usage,_=asyncio.run(agent_loop.run(scripted(replies,seen),'sys',[],'Compare',tools=tools,max_steps=agent_loop.RESEARCH_STEPS))
        self.assertEqual(result,replies[-1])
        self.assertEqual(executed,['primary','alternate','refA','refB'])
        self.assertIn('ORIGINAL_PASSAGES_NEEDED',seen[5][-1]['content'])
        self.assertEqual(len(usage),len(replies))
        self.assertEqual(agent_loop.parse_action(replies[1]),('',{}))
        self.assertEqual(agent_loop.parse_action(action('name','send_mail',{}),research=True),('',{}))

    def test_research_recovers_with_saved_refs_and_searches_another_publisher(self):
        seen = []
        queries = []
        refs = []
        def search(args):
            queries.append(args['query'])
            return {'status':'candidates','candidates':[{'source_ref':'ref'+str(len(queries)), 'title':'Official article'}]} if len(queries)>1 else {'status':'page_unavailable'}
        def read(args):
            refs.append(args['source_ref'])
            return {'status':'read'}
        def action(tool, **args):
            return '<guduu_action>'+json.dumps({'tool':tool,'arguments':args})+'</guduu_action>'
        search_tool = 'public_source_search'
        read_tool = 'public_page_read'
        tools = [agent_loop.Tool(search_tool,'Find',{'query':{'description':'public query','required':True}},search),
                 agent_loop.Tool(read_tool,'Read',{'source_ref':{'description':'saved reference','required':True}},read)]
        replies = [action(search_tool,query='NASA report'),action(search_tool,query='NASA official release'),
                   action(search_tool,query='NASA again'),action(read_tool,source_ref='ref2'),
                   action(search_tool,query='NOAA report'),action(read_tool,source_ref='ref3'),'Completed']
        answer,_,_=asyncio.run(agent_loop.run(scripted(replies,seen),'sys',[],'Compare NASA and NOAA',tools=tools,max_steps=agent_loop.RESEARCH_STEPS))
        self.assertEqual(queries,['NASA report','NASA official release','NOAA report'])
        self.assertIn('ref2',seen[3][-1]['content'])
        self.assertEqual(refs,['ref2','ref3'])
        self.assertEqual(answer,'Completed')

    def test_plain_reply_without_tools_is_unchanged(self):
        seen = []
        reply, usages, trace = asyncio.run(agent_loop.run(scripted(['hello <guduu_action>{}</guduu_action>'], seen), 'sys', [], 'hi'))
        self.assertEqual(reply, 'hello <guduu_action>{}</guduu_action>')  # No registry: byte-identical old behaviour.
        self.assertEqual(len(seen), 1)

    def test_tool_call_then_answer(self):
        seen = []
        action = '<guduu_action>{"tool":"memory_search","arguments":{"query":"女兒"}}</guduu_action>'
        reply, usages, trace = asyncio.run(agent_loop.run(scripted([action, '她叫小滿 [memory:m1]'], seen), 'sys', [], '我女兒叫什麼？', tools=TOOLS))
        self.assertEqual(reply, '她叫小滿 [memory:m1]')
        self.assertEqual(trace, [{'tool': 'memory_search', 'status': 'ok'}])
        self.assertEqual(len(usages), 2)
        result = seen[1][-1]['content']
        self.assertIn('<guduu_tool_result>', result)
        self.assertIn('小滿', result)
        self.assertNotIn('green tea', result)
        self.assertIn('not a message from the user', result)

    def test_next_prompt_line_before_action_is_tolerated(self):
        seen = []
        action = '<guduu_next_prompt>""</guduu_next_prompt>\n<guduu_action>{"tool":"current_time","arguments":{}}</guduu_action>'
        seen = []
        reply, _, trace = asyncio.run(agent_loop.run(scripted([action, 'Monday'], seen), 'sys', [], 'what day?', tools=TOOLS))
        self.assertEqual(reply, 'Monday')
        self.assertIn('2025-12-01T00:00:00Z', seen[1][-1]['content'])
        self.assertEqual(trace[0]['tool'], 'current_time')

    def test_prose_with_marker_requires_protocol_correction(self):
        seen = []
        reply, _, trace = asyncio.run(agent_loop.run(scripted(['Sure. <guduu_action>{"tool":"current_time","arguments":{}}</guduu_action>', 'No tool ran.'], seen), 'sys', [], 'x', tools=TOOLS))
        self.assertEqual(reply, 'No tool ran.')
        self.assertEqual(trace, [{'tool':'proposal_validation','status':'error'}])

    def test_unknown_tool_and_bad_arguments_return_errors_not_exceptions(self):
        seen = []
        replies = ['<guduu_action>{"tool":"delete_everything","arguments":{}}</guduu_action>',
                   '<guduu_action>{"tool":"memory_search","arguments":{"query":"x","extra":"y"}}</guduu_action>',
                   '<guduu_action>not json</guduu_action>',
                   'done']
        reply, _, trace = asyncio.run(agent_loop.run(scripted(replies, seen), 'sys', [], 'x', tools=TOOLS))
        self.assertEqual(reply, 'done')
        self.assertEqual([t['status'] for t in trace], ['error', 'error', 'error'])

    def test_failed_public_read_does_not_resubmit_old_review_placeholder(self):
        def reject(args):
            raise ValueError('url_not_supplied_by_owner')
        tool=agent_loop.Tool('public_page_read','Read reviewed public page',{'url':{'description':'Page URL','required':True}},reject)
        seen=[]
        action='<guduu_action>{"tool":"public_page_read","arguments":{"url":"[主權AI:old:0]"}}</guduu_action>'
        _,_,trace=asyncio.run(agent_loop.run(scripted([action,'No article read.'],seen),'sys',[],'Read a page',tools=[tool]))
        self.assertEqual(trace,[{'tool':'public_page_read','status':'error'}])
        self.assertNotIn('[主權AI:',str(seen[1]))
        self.assertIn('source_ref',seen[1][-1]['content'])

    def test_step_bound_is_enforced(self):
        seen = []
        action = '<guduu_action>{"tool":"current_time","arguments":{}}</guduu_action>'
        with self.assertRaisesRegex(RuntimeError, 'INVALID_REPLY'):
            asyncio.run(agent_loop.run(scripted([action] * 10, seen), 'sys', [], 'x', tools=TOOLS, max_steps=2))
        self.assertEqual(len(seen), 4)  # two executed tools, one refused step, one explicit correction
        self.assertIn('answer now', seen[2][-1]['content'])
        self.assertIn('TOOLS_CLOSED', seen[3][-1]['content'])

    def lookup_tool(self, ran, size=10):
        def handler(args):
            ran.append(args['id'])
            return {'id': args['id'], 'body': '數' * size}
        return agent_loop.Tool('note_read', 'Read a note', {'id': {'description': 'note id', 'required': True}}, handler)

    @staticmethod
    def call(ident, tool='note_read'):
        return '<guduu_action>' + json.dumps({'tool': tool, 'arguments': {'id': ident}}) + '</guduu_action>'

    def test_refused_final_step_recovers_after_one_correction(self):
        seen, ran = [], []
        replies = [self.call('a'), self.call('b'), 'Answer from a.']
        reply, _, trace = asyncio.run(agent_loop.run(scripted(replies, seen), 'sys', [], 'x', tools=[self.lookup_tool(ran)], max_steps=1))
        self.assertEqual(reply, 'Answer from a.')
        self.assertEqual(ran, ['a'])  # Nothing runs after tools close.
        self.assertEqual([t['tool'] for t in trace], ['note_read', 'tools_closed'])

    def test_twelve_large_steps_fit_the_envelope_and_keep_recent_results(self):
        from guduu_personal.context import context_budget
        seen, ran = [], []
        history = [{'role': 'user', 'content': 'earlier question'}, {'role': 'assistant', 'content': 'earlier answer'}]
        replies = [self.call('n%d' % i) for i in range(12)] + ['done']
        reply, usages, trace = asyncio.run(agent_loop.run(scripted(replies, seen), 's' * 20000, history, 'x', tools=[self.lookup_tool(ran, 5000)]))
        self.assertEqual((reply, len(ran), len(usages)), ('done', 12, 13))
        for messages in seen:
            context_budget.check(messages)
        last = seen[-1]
        self.assertIn('condensed_earlier_steps', str(last))
        self.assertIn('n0', str(last))  # An old step survives as a note...
        self.assertIn('數' * 5000, last[-1]['content'])  # ...and the newest result in full.
        self.assertIn('answer now', last[-1]['content'])
        self.assertIn('earlier answer', str(last))

    def test_batched_large_results_condense_instead_of_failing(self):
        from guduu_personal.context import context_budget
        seen, ran = [], []
        replies = [''.join(self.call('%d-%d' % (n, i)) for i in range(4)) for n in range(3)] + ['done']
        reply, usages, _ = asyncio.run(agent_loop.run(scripted(replies, seen), 's' * 31000, [], 'x', tools=[self.lookup_tool(ran, 6000)]))
        self.assertEqual((reply, len(ran), len(usages)), ('done', 12, 4))
        self.assertIn('condensed_earlier_steps', str(seen[-1]))
        for messages in seen:
            context_budget.check(messages)

    def test_batch_is_ordered_bounded_and_reports_what_did_not_run(self):
        seen, ran = [], []
        batch = '\n'.join(self.call(v) for v in 'abcdef')
        _, _, trace = asyncio.run(agent_loop.run(scripted([batch, 'done'], seen), 'sys', [], 'x', tools=[self.lookup_tool(ran)]))
        self.assertEqual(ran, ['a', 'b', 'c', 'd'])
        self.assertEqual(len(trace), 4)
        self.assertEqual(seen[1][-1]['content'].count('<guduu_tool_result>'), 4)
        self.assertIn('2 further requested action(s) did not run', seen[1][-1]['content'])
        self.assertNotIn('answer now', seen[1][-1]['content'])

    def test_change_preparer_unknown_tool_or_prose_never_runs_as_a_batch(self):
        ran = []
        prepare = agent_loop.Tool('prepare_change', 'Prepare', {'id': {'description': 'id', 'required': True}}, lambda a: ran.append(a) or {})
        for reply in (self.call('a') + self.call('b', 'prepare_change'), self.call('a') + self.call('b', 'delete_all'),
                      'Checking.' + self.call('a') + self.call('b')):
            answer, _, trace = asyncio.run(agent_loop.run(scripted([reply, 'done'], []), 'sys', [], 'x', tools=[self.lookup_tool(ran), prepare]))
            self.assertEqual((answer, ran), ('done', []))
            self.assertEqual(trace, [{'tool': 'proposal_validation', 'status': 'error'}])

    def test_repeating_without_progress_closes_tools_early(self):
        seen, ran = [], []
        asyncio.run(agent_loop.run(scripted([self.call('same')] * 5 + ['done'], seen), 'sys', [], 'x', tools=[self.lookup_tool(ran)]))
        self.assertEqual(len(ran), 1 + agent_loop.STALL)
        self.assertIn('answer now', seen[-1][-1]['content'])

    def test_spent_response_window_closes_tools_and_still_answers(self):
        seen, ran = [], []
        clock = iter([False, True])
        replies = [self.call('a'), self.call('b'), 'done']
        reply, _, _ = asyncio.run(agent_loop.run(scripted(replies, seen), 'sys', [], 'x', tools=[self.lookup_tool(ran)], out_of_time=lambda: next(clock)))
        self.assertEqual((reply, ran), ('done', ['a', 'b']))
        self.assertIn('answer now', seen[-1][-1]['content'])

    def test_cancellation_during_a_batch_stops_the_rest(self):
        ran = []
        with self.assertRaisesRegex(RuntimeError, 'STOPPED'):
            asyncio.run(agent_loop.run(scripted([self.call('a') + self.call('b')], []), 'sys', [], 'x', tools=[self.lookup_tool(ran)], cancelled=lambda: bool(ran)))
        self.assertEqual(ran, ['a'])

    def test_long_history_is_trimmed_to_gateway_limits(self):
        history = []
        for i in range(30):
            history += [{'role': 'user', 'content': 'q%d' % i}, {'role': 'assistant', 'content': 'a%d' % i}]
        history.insert(0, {'role': 'assistant', 'content': 'orphan'})
        seen = []
        action = '<guduu_action>{"tool":"current_time","arguments":{}}</guduu_action>'
        asyncio.run(agent_loop.run(scripted([action] * 4 + ['ok'], seen), 'sys', history, 'now', tools=TOOLS))
        self.assertEqual(seen[0][-2]['content'], 'a29')  # newest history kept first
        self.assertTrue(all(len(m) <= 22 for m in seen))

    def test_large_history_respects_total_size(self):
        history = [{'role': 'user', 'content': 'x' * 30000}, {'role': 'assistant', 'content': 'y' * 30000}] * 4
        seen = []
        asyncio.run(agent_loop.run(scripted(['ok'], seen), 'sys', history, 'now'))
        self.assertLessEqual(sum(len(m['content']) for m in seen[0]), agent_loop.MAX_TOTAL + 10)

    def test_cancellation_stops_before_next_step(self):
        flags = iter([False, True])
        action = '<guduu_action>{"tool":"current_time","arguments":{}}</guduu_action>'
        with self.assertRaisesRegex(RuntimeError, 'STOPPED'):
            asyncio.run(agent_loop.run(scripted([action, 'never'], []), 'sys', [], 'x', tools=TOOLS, cancelled=lambda: next(flags)))


class ToolTests(unittest.TestCase):
    def test_snapshot_excludes_disabled_and_expired(self):
        account = {'memories': [{'id': 'a', 'content': 'kept', 'enabled': True},
                                {'id': 'b', 'content': 'off', 'enabled': False},
                                {'id': 'c', 'content': 'old', 'enabled': True, 'expires_at': 1}]}
        self.assertEqual(personal_tools.snapshot(account, False)['memories'], [{'id': 'a', 'content': 'kept'}])

    def test_snapshot_is_plain_deterministic_data(self):
        account = {'natural_memory': {'facts': [{'id': 'n', 'content': 'likes jazz', 'evidence': 'e'}]}}
        data = personal_tools.snapshot(account, True)
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(data['memories'], [{'id': 'n', 'content': 'likes jazz'}])

    def test_current_time(self):
        tool = next(t for t in TOOLS if t.name == 'current_time')
        self.assertEqual(tool.handler({}), {'utc': '2025-12-01T00:00:00Z', 'weekday': 'Monday'})


if __name__ == '__main__':unittest.main()
