# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline native SDK contract tests; no Cloud checkout or provider calls."""
import asyncio
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx


from guduu_personal.models import runtime
from guduu_personal.models.native_provider import LLMSettings
from guduu_personal.models.native_provider import Message
from openai import AsyncOpenAI


class NativeRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_receipt_reaches_agent_and_meter_without_retry(self):
        route = {'model': 'search-fixture'}
        calls = []
        clients = []
        async def handle(request):
            calls.append(request)
            self.assertEqual(request.extensions['timeout']['read'], 200)
            self.assertGreater(clients[0].response_deadline - time.monotonic(), 200)
            body = json.loads(request.content)
            self.assertEqual(body['max_tokens'], 8192)
            self.assertEqual(body['web_search'], 'auto')
            self.assertNotIn('<guduu_next_prompt>', body['messages'][0]['content'])
            return httpx.Response(200, json={
                'id': 'fixture', 'object': 'chat.completion', 'created': 0,
                'model': route['model'], 'choices': [{'index': 0,
                    'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'Answer'}}],
                'usage': {'prompt_tokens': 4, 'completion_tokens': 2, 'total_tokens': 6,
                          'web_search': {'usage': {'user_search_charge': 0, 'count': 1}}}})

        original = runtime.SingleCall
        class OfflineSingleCall(original):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.unused_client = self.client
                self.client = AsyncOpenAI(api_key='fixture', base_url='https://fixture.invalid/api/personal-dialogue/v1',
                                          timeout=self.settings.timeout, max_retries=0,
                                          http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
                clients.append(self)
            async def close(self):
                await super().close()
                await self.unused_client.close()
        meter = Mock()
        meter.reserve.side_effect = lambda rows, maximum: maximum
        meter.dispatch_key.return_value = None
        settings = {'endpoint': 'https://fixture.invalid/api/personal-dialogue/v1', 'key': 'fixture',
                    'model': 'initial', '_meter': meter, '_web_search': True,
                    '_final_route': lambda rows: {'model': route['model'], 'key': 'fixture',
                        '_meter': meter, '_web_search': True, '_search_input_bound': 65536}}
        with patch.object(runtime, 'SingleCall', OfflineSingleCall):
            answer, usage = await runtime._generate(settings, [], 'Explain the result.', 'offline-fixture', next_prompt=True)
        self.assertEqual(answer, 'Answer')
        self.assertEqual(usage['total_tokens'], 6)
        self.assertEqual(usage['web_search']['usage']['user_search_charge'], 0)
        self.assertEqual(usage['web_search']['usage']['count'], 1)
        self.assertEqual(len(calls), 1)
        meter.reserve.assert_called_once()
        self.assertEqual(meter.search_input_bound, 65536)
        self.assertIs(meter.web_search, True)
        meter.dispatch.assert_called_once()
        self.assertEqual(meter.finish.call_args_list[0].args[0]['total_tokens'], 6)

    async def test_channel_sdk_request_keeps_45_seconds_and_2048_tokens(self):
        calls = []
        async def handle(request):
            calls.append(request)
            self.assertEqual(request.extensions['timeout']['read'], 45)
            self.assertEqual(json.loads(request.content)['max_tokens'], 2048)
            return httpx.Response(200, json={'id': 'fixture', 'object': 'chat.completion', 'created': 0,
                'model': 'channel', 'choices': [{'index': 0, 'finish_reason': 'stop',
                'message': {'role': 'assistant', 'content': 'answer'}}],
                'usage': {'prompt_tokens': 3, 'completion_tokens': 2, 'total_tokens': 5}})
        meter = Mock()
        meter.reserve.side_effect = lambda rows, maximum: maximum
        meter.dispatch_key.return_value = None
        llm = runtime.SingleCall(LLMSettings(base_url='https://fixture.invalid/v1', model='initial', api_key='fixture', max_tokens=2048,
                                            timeout=45, max_retries=0, stream=False, vision='off'),
            meter=meter, final_route=lambda rows: {'model': 'channel', 'key': 'fixture', '_meter': meter,
                                                  '_web_search': False})
        await llm.client.close()
        llm.client = AsyncOpenAI(api_key='fixture', timeout=45, max_retries=0,
                                http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
        try:
            reply = await llm.ask([Message(role='user', content='Question')])
            self.assertEqual(reply.content, 'answer')
            self.assertEqual(len(calls), 1)
        finally:
            await llm.close()
