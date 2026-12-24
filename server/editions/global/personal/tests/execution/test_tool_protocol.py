# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Registry failures must happen before any model or tool side effect."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock
from guduu_personal.execution import agent_loop
from guduu_personal.execution import tool_protocol


class ProtocolTests(unittest.TestCase):
    def tool(self, **changes):
        values=dict(name='lookup', description='Read fixture', parameters={'query': {'description':'Query', 'required':True, 'max':8}}, handler=Mock(return_value={'ok':True}))
        values.update(changes)
        return tool_protocol.Tool(**values)

    def test_duplicate_never_dispatches_or_overwrites(self):
        first,second=self.tool(),self.tool()
        step=AsyncMock()
        with self.assertRaisesRegex(ValueError,'DUPLICATE_TOOL'):
            asyncio.run(agent_loop.run(step,'system',[],'text',[first,second]))
        with self.assertRaisesRegex(ValueError,'DUPLICATE_TOOL'):
            agent_loop.instructions([first,second],4)
        step.assert_not_called();first.handler.assert_not_called();second.handler.assert_not_called()

    def test_malformed_definitions_fail_before_dispatch(self):
        bad=[{'name':'app.write'}, {'handler':None}, {'description':''}, {'parameters':[]},
             {'parameters':{'query':{'description':'Query','required':'yes'}}},
             {'parameters':{'query':{'description':'Query','max':True}}},
             {'parameters':{'query':{'description':'Query','max':0}}},
             {'parameters':{'query':{'description':'Query','type':'array'}}}]
        for changes in bad:
            with self.subTest(changes=changes):
                step=AsyncMock()
                with self.assertRaises(ValueError):
                    asyncio.run(agent_loop.run(step,'system',[],'text',[self.tool(**changes)]))
                step.assert_not_called()

    def test_invalid_input_does_not_invoke_handler(self):
        for arguments in ({}, {'query':1}, {'query':'too long here'}, {'query':'ok','extra':'x'}):
            with self.subTest(arguments=arguments):
                tool=self.tool()
                action='<guduu_action>'+json.dumps({'tool':'lookup','arguments':arguments})+'</guduu_action>'
                step=AsyncMock(side_effect=[(action,{}),('done',{})])
                _,_,trace=asyncio.run(agent_loop.run(step,'system',[],'text',[tool]))
                tool.handler.assert_not_called();self.assertEqual(trace,[{'tool':'lookup','status':'error'}])

    def test_invalid_result_is_error_and_never_retried(self):
        for payload in ({'value':float('nan')}, {'bad':object()}):
            with self.subTest(payload=payload):
                tool=self.tool(handler=Mock(return_value=payload))
                step=AsyncMock(side_effect=[('<guduu_action>{"tool":"lookup","arguments":{"query":"ok"}}</guduu_action>',{}),('done',{})])
                _,_,trace=asyncio.run(agent_loop.run(step,'system',[],'text',[tool]))
                tool.handler.assert_called_once_with({'query':'ok'})
                self.assertEqual(trace,[{'tool':'lookup','status':'error'}])
                self.assertIn('INVALID_TOOL_RESULT',step.call_args_list[1].args[0][-1]['content'])

    def test_async_handler_and_manifest_remain_compatible(self):
        handler=AsyncMock(return_value={'z':1,'a':2})
        tool=self.tool(handler=handler)
        self.assertIs(agent_loop.Tool,tool_protocol.Tool)
        manifest=tool_protocol.manifest([tool])
        self.assertEqual(manifest['version'],1)
        manifest['tools'][0]['parameters']['query']['max']=1
        self.assertEqual(tool.validate({'query':'okay'}),{'query':'okay'})
        self.assertEqual(asyncio.run(tool_protocol.invoke(tool,{'query':'ok'})),{'z':1,'a':2})
        handler.assert_awaited_once()

    def test_generator_registry_is_not_consumed_before_execution(self):
        tool=self.tool()
        step=AsyncMock(side_effect=[('<guduu_action>{"tool":"lookup","arguments":{"query":"ok"}}</guduu_action>',{}),('done',{})])
        asyncio.run(agent_loop.run(step,'system',[],'text',(t for t in [tool])))
        tool.handler.assert_called_once()
