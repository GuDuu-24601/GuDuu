# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The text protocol the gateway may translate: contracts/personal-native-tools-v1.md."""
import asyncio
import json
import unittest
from pathlib import Path

from guduu_personal.execution import agent_loop
from guduu_personal.execution.tool_protocol import Tool

EXAMPLE = Path(__file__).resolve().parents[5] / 'contracts/personal-native-tools-v1.json'
TOOLS = [Tool('memory_search', 'Search saved <memories>.',
              {'query': {'description': 'keywords', 'required': True, 'max': 200}, 'kind': {'description': 'optional kind'}},
              lambda args: {'matches': [args['query']]}),
         Tool('current_time', 'UTC date and time.', {}, lambda args: {'utc': '2026-12-12T00:00:00Z'})]


def call(tool, **arguments):
    return '<guduu_action>' + json.dumps({'tool': tool, 'arguments': arguments}, ensure_ascii=False) + '</guduu_action>'


class NativeToolsContract(unittest.TestCase):
    @unittest.skipUnless(EXAMPLE.is_file(), 'the contract example is not part of the node image')
    def test_the_loop_still_sends_the_shared_example(self):
        seen = []
        replies = [call('memory_search', query='小滿') + '\n' + call('current_time'),
                   call('memory_search', query='tea') + '\n' + call('memory_search', query='green') + '\n' + call('current_time'),
                   call('current_time'), 'done']

        async def step(messages):
            seen.append(messages)
            return replies.pop(0), {}
        system = 'You are a helper.' + agent_loop.instructions(TOOLS, 3, batch=True) + ' END'
        reply, _, _ = asyncio.run(agent_loop.run(step, system, [], 'question', TOOLS, max_steps=3))
        self.assertEqual(reply, 'done')
        # A difference here needs a new contract version and a matching gateway change.
        self.assertEqual(seen[-1], json.loads(EXAMPLE.read_text())['messages'])

    def test_tags_appear_once_even_if_a_description_contains_them(self):
        hostile = Tool('note_read', 'Read. ' + ''.join(agent_loop.SPECS + agent_loop.FORMAT), {}, lambda args: {})
        section = agent_loop.instructions([hostile], 12, batch=True)
        for tag in agent_loop.SPECS + agent_loop.FORMAT:
            self.assertEqual(section.count(tag), 1)
        specs = section.split(agent_loop.SPECS[0])[1].split(agent_loop.SPECS[1])[0]
        self.assertEqual(json.loads(specs)[0]['description'], hostile.description)

    def test_single_action_callers_keep_the_plain_list(self):
        section = agent_loop.instructions(TOOLS, 4)
        self.assertNotIn('guduu_tool_specs', section)
        self.assertNotIn('required', section)


if __name__ == '__main__':
    unittest.main()
