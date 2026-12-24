# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline regressions for the production single-call adapter; no provider calls."""
import ast
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import httpx

SOURCE = (Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py').read_text()
TREE = ast.parse(SOURCE)

class Provider:
    def __init__(self, settings):
        self.settings = settings
        self.client = SimpleNamespace(api_key='test', _client=SimpleNamespace(), base_url='https://fixture.invalid/v1')
        self.calls = 0
        self.failure = None
    async def ask(self, messages, **kwargs):
        self.calls += 1
        if self.failure:
            raise self.failure
        return SimpleNamespace(content='complete', tool_calls=None, usage=USAGE, finish_reason=getattr(self,'reason','stop'))

USAGE = {'prompt_tokens': 1854, 'completion_tokens': 2044, 'total_tokens': 3898}
namespace = {'OpenAIChatLLM': Provider, 'asyncio': asyncio}
# Compile the actual production definitions while excluding optional agent dependencies.
exec(compile(ast.Module(body=[n for n in TREE.body if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in ('error_usage', 'SingleCall')], type_ignores=[]), 'runtime.py', 'exec'), namespace)

class ProviderFailure(Exception):
    def __init__(self, envelope, body=None):
        self.response = httpx.Response(503, json=envelope)
        self.body = body

class RuntimeErrorUsageTests(unittest.TestCase):
    def test_bounded_reservation_is_the_provider_output_limit(self):
        adapter,meter=self.adapter()
        meter.reserve.return_value=600
        asyncio.run(adapter._ask([]))
        self.assertEqual(adapter.settings.max_tokens,600)
        self.assertEqual(adapter.calls,1)
        meter.dispatch.assert_called_once()

    def adapter(self):
        meter = Mock()
        meter.dispatch_key.return_value = None
        return namespace['SingleCall'](SimpleNamespace(max_tokens=8192), meter=meter), meter

    def test_sdk_error_subobject_does_not_hide_usage(self):
        error = ProviderFailure({'error': {'message': 'unavailable'}, 'usage': USAGE}, {'message': 'unavailable'})
        self.assertEqual(namespace['error_usage'](error), USAGE)

    def test_truncated_reply_remains_failure_and_settles_once(self):
        adapter, meter = self.adapter()
        adapter.failure = ProviderFailure({'usage': USAGE})
        with self.assertRaises(ProviderFailure):
            asyncio.run(adapter._ask([]))
        self.assertEqual(meter.finish.call_args_list[0].args, (USAGE,))
        self.assertEqual(adapter.calls, 1)
        with self.assertRaisesRegex(RuntimeError, 'CALL_LIMIT'):
            asyncio.run(adapter._ask([]))
        self.assertEqual(adapter.calls, 1)
        meter.reserve.assert_called_once_with([], 8192)
        meter.dispatch.assert_called_once()

    def test_partial_200_is_charged_but_never_delivered_or_replayed(self):
        adapter, meter = self.adapter()
        adapter.reason = "length"
        with self.assertRaisesRegex(RuntimeError, "MODEL_OUTPUT_TRUNCATED"):
            asyncio.run(adapter._ask([]))
        self.assertEqual(meter.finish.call_args_list[0].args, (USAGE,))
        with self.assertRaisesRegex(RuntimeError, "CALL_LIMIT"):
            asyncio.run(adapter._ask([]))
        meter.dispatch.assert_called_once()
        self.assertEqual(adapter.calls, 1)

    def test_success_retains_usage_and_single_dispatch(self):
        adapter, meter = self.adapter()
        self.assertEqual(asyncio.run(adapter._ask([])).content, 'complete')
        self.assertEqual(meter.finish.call_args_list[0].args, (USAGE,))
        self.assertEqual(adapter.calls, 1)

    def test_unavailable_without_usage_is_unknown(self):
        adapter, meter = self.adapter()
        adapter.failure = ProviderFailure({'error': {'message': 'unavailable'}})
        with self.assertRaises(ProviderFailure):
            asyncio.run(adapter._ask([]))
        self.assertEqual(meter.finish.call_args_list[0].args, (None,))

    def test_malformed_or_oversized_usage_is_rejected(self):
        for usage in ({}, {'prompt_tokens': True, 'completion_tokens': 1, 'total_tokens': 2},
                      {'prompt_tokens': 1, 'completion_tokens': -1, 'total_tokens': 0},
                      {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 3}):
            self.assertIsNone(namespace['error_usage'](ProviderFailure({'usage': usage})))
        self.assertIsNone(namespace['error_usage'](ProviderFailure({'usage': USAGE, 'padding': 'x'*100001})))

    def test_receipts_do_not_leak_between_instances(self):
        one, first = self.adapter()
        two, second = self.adapter()
        one.failure = ProviderFailure({'usage': USAGE})
        with self.assertRaises(ProviderFailure): asyncio.run(one._ask([]))
        two.failure = ProviderFailure({'error': 'unavailable'})
        with self.assertRaises(ProviderFailure): asyncio.run(two._ask([]))
        self.assertEqual(second.finish.call_args_list[0].args, (None,))

    def test_actual_meter_settles_error_usage_once_despite_finally(self):
        from guduu_personal.billing.usage_transport import MeteredCall
        journal = Mock()
        meter = MeteredCall(journal, 'personal', 'owner', task='task', purpose='dialogue', model='model')
        adapter = namespace['SingleCall'](SimpleNamespace(max_tokens=8192), meter=meter)
        cached = dict(USAGE, prompt_tokens_details={'cached_tokens': 400, 'cache_write_5m_tokens': 100, 'cache_write_1h_tokens': 50})
        adapter.failure = ProviderFailure({'usage': cached})
        with self.assertRaises(ProviderFailure): asyncio.run(adapter._ask([]))
        journal.settle.assert_called_once_with('personal', 'owner', meter.identity, cached, not_dispatched=False)
        self.assertTrue(meter.finished)
        self.assertEqual(journal.reserve_tokens.call_args.args[-1], 8192)
        meter.finish(None)
        self.assertEqual(journal.settle.call_count, 1)

    def test_invalid_cache_details_are_not_silently_charged_as_uncached(self):
        for details in ({'cached_tokens':True}, {'cached_tokens':1855}, {'cached_tokens':1800,'cache_write_5m_tokens':100}):
            self.assertIsNone(namespace['error_usage'](ProviderFailure({'usage':dict(USAGE,prompt_tokens_details=details)})))


    def test_budget_refusal_prevents_dispatch(self):
        adapter, meter = self.adapter()
        meter.reserve.side_effect = RuntimeError('budget confirmation required')
        with self.assertRaisesRegex(RuntimeError, 'budget confirmation'):
            asyncio.run(adapter._ask([]))
        self.assertEqual(adapter.calls, 0)
        meter.dispatch.assert_not_called()

if __name__ == '__main__': unittest.main()


def test_reported_usage_near_the_limit_is_diagnostic_only():
    from guduu_personal.models.runtime import failure_reason
    usage = dict(prompt_tokens=590, completion_tokens=764, total_tokens=1354)
    failure = ProviderFailure({"usage": usage})
    assert failure_reason(failure, 768) == "MODEL_503_NEAR_OUTPUT_LIMIT"
    assert failure_reason(failure, 2048) is None
    assert failure_reason(ProviderFailure({}), 768) is None
    assert failure_reason(RuntimeError("MODEL_OUTPUT_TRUNCATED"), 768) == "MODEL_OUTPUT_TRUNCATED"
