# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""A turn without tools sends the system prompt that was fitted to the size limit; no network or model calls."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from openai import AsyncOpenAI

from guduu_personal.context import context_budget
from guduu_personal.execution import execution_trace
from guduu_personal.models import runtime


class OneShotPromptFit(unittest.IsolatedAsyncioTestCase):
    async def reply(self, guide, history=()):
        calls = []

        async def handle(request):
            calls.append(json.loads(request.content))
            return httpx.Response(200, json={
                'id': 'fixture', 'object': 'chat.completion', 'created': 0, 'model': 'local',
                'choices': [{'index': 0, 'finish_reason': 'stop',
                             'message': {'role': 'assistant', 'content': 'Answer'}}],
                'usage': {'prompt_tokens': 4, 'completion_tokens': 2, 'total_tokens': 6}})

        class Offline(runtime.SingleCall):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.unused_client = self.client
                self.client = AsyncOpenAI(api_key='fixture', base_url='https://fixture.invalid/v1', max_retries=0,
                                          http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))

            async def close(self):
                await super().close()
                await self.unused_client.close()

        # The same shape as a node using its own API: no meter, route or tools.
        settings = {'endpoint': 'https://fixture.invalid/v1', 'key': 'fixture', 'model': 'local'}
        token = execution_trace._scope.set((SimpleNamespace(), 'actor', 'one-shot'))
        try:
            with patch.object(runtime, 'SingleCall', Offline), patch.object(execution_trace, 'emit'):
                context_budget.component('capabilities', guide)
                context_budget.fallback(guide, 'SHORT GUIDE')
                answer, _ = await runtime._generate(settings, list(history), 'What is 17 plus 25?', 'thread',
                                                    cooperation_prompt=guide)
        finally:
            execution_trace._scope.reset(token)
        self.assertEqual(answer, 'Answer')
        self.assertEqual(len(calls), 1)
        return calls[0]['messages']

    async def test_oversized_guide_is_sent_in_its_smaller_form(self):
        guide = 'FULL GUIDE ' + 'x' * context_budget.SYSTEM
        history = [{'role': 'user', 'content': 'Hello'}, {'role': 'assistant', 'content': 'Hi'}]
        rows = await self.reply(guide, history)
        self.assertLessEqual(len(rows[0]['content']), context_budget.SYSTEM)
        self.assertIn('SHORT GUIDE', rows[0]['content'])
        self.assertNotIn('FULL GUIDE', rows[0]['content'])
        self.assertEqual([row['role'] for row in rows], ['system', 'user', 'assistant', 'user'])
        self.assertEqual(rows[-1]['content'], 'What is 17 plus 25?')

    async def test_guide_that_fits_is_sent_unchanged(self):
        rows = await self.reply('FULL GUIDE')
        self.assertIn('FULL GUIDE', rows[0]['content'])
        self.assertNotIn('SHORT GUIDE', rows[0]['content'])


if __name__ == '__main__':
    unittest.main()
