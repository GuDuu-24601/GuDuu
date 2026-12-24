# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Device proposals remain inert final answers, never server-side write calls."""
import asyncio
import json
import unittest
from guduu_personal.execution import agent_loop
from guduu_personal.catalog import personal_tools
from guduu_personal.catalog import native_capabilities
from test_agent_loop import scripted

class CardProtocol(unittest.TestCase):
    def test_wrong_transport_recovers_to_read_then_inert_card(self):
        idea = dict(id='idea-one', revision='rev-one', text='Compare three guides', stage='inbox')
        tools = personal_tools.build({'ideas':[idea]})
        original = dict(idea)
        card = '```guduu-action\n' + json.dumps(dict(intent='app.idea_edit', title='Review', params=dict(context='current', id=idea['id'], revision=idea['revision'], text='Compare four guides'))) + '\n```'
        replies = ['<guduu_action>{"tool":"app.idea_edit","arguments":{"text":"Compare four guides"}}</guduu_action>',
                   '<guduu_action>{"tool":"idea_details","arguments":{"id":"idea-one"}}</guduu_action>', card]
        seen = []
        reply, usages, trace = asyncio.run(agent_loop.run(scripted(replies, seen), 'sys', [], 'Show edit first', tools=tools))
        self.assertEqual(reply, card)
        self.assertEqual(idea, original)
        self.assertEqual(trace, [{'tool':'unknown','status':'error'}, {'tool':'idea_details','status':'ok'}])
        self.assertIn('"executed": false', seen[1][-1]['content'])
        self.assertIn('idea_details', seen[1][-1]['content'])
        self.assertIn('not callable tools', seen[1][-1]['content'])
        self.assertIn('rev-one', seen[2][-1]['content'])
        self.assertTrue(native_capabilities.pending_idea_action(reply, {'version':3}))

    def test_unknown_tool_does_not_grant_device_actions(self):
        seen=[]
        tool=agent_loop.Tool('current_time','Read clock',{},lambda args:{'utc':'now'})
        replies=['<guduu_action>{"tool":"app.idea_delete","arguments":{}}</guduu_action>','Cannot offer that action on this device.']
        reply,_,trace=asyncio.run(agent_loop.run(scripted(replies,seen),'No device report',[],'delete',tools=[tool]))
        self.assertEqual(trace,[{'tool':'unknown','status':'error'}])
        self.assertIn('If the current device report allows',seen[1][-1]['content'])
        self.assertNotIn('```guduu-action',reply)
