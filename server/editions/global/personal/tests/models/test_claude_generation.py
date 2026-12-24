# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator-set Claude tiers: offline, with the provider and catalog replaced."""
import ast
import asyncio
import base64
import json
from pathlib import Path
import re
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from flask import Flask, request, jsonify, g

import claude_generation
from guduu_personal.context import conversation_judgment
from terminal_stream import ModelStream

HERE = Path(__file__).resolve().parents[2]
SETTING = {'tiers': {'standard': {'effort': 'medium'},
                     'complex': {'effort': 'high', 'max_tokens': 16000, 'timeout_seconds': 180},
                     'expert': {'effort': 'xhigh', 'max_tokens': 32000, 'timeout_seconds': 300}},
           'truncated_replies': True}


def functions(name, wanted, scope):
    source = HERE / ('guduu_personal/models/runtime.py' if name == 'runtime.py' else name)
    tree = ast.parse(source.read_text())
    body = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in wanted]
    exec(compile(ast.Module(body=body, type_ignores=[]), name, 'exec'), scope)
    return scope


def route(difficulty=None):
    value = {'actor': 'a' * 64, 'id': 'b' * 32, 'revision': 'revision', 'model_id': 'model'}
    if difficulty:
        value['difficulty'] = difficulty
    return 'guduu-route.' + base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=') + '.signature'


class SettingTests(unittest.TestCase):
    def test_valid_setting_and_defaults(self):
        self.assertEqual(claude_generation.validate({}), {'tiers': {}, 'channel_tiers': {}, 'truncated_replies': False, 'google_models': False})
        self.assertEqual(claude_generation.validate(SETTING)['tiers']['expert']['max_tokens'], 32000)

    def test_invalid_settings_refused(self):
        for bad in ([], {'other': 1}, {'tiers': {'hard': {}}}, {'tiers': {'expert': {'effort': 'extreme'}}},
                    {'tiers': {'expert': {'max_tokens': 8192, 'timeout_seconds': 300}}},
                    {'tiers': {'expert': {'max_tokens': 64001, 'timeout_seconds': 300}}},
                    {'tiers': {'expert': {'max_tokens': True, 'timeout_seconds': 300}}},
                    {'tiers': {'expert': {'max_tokens': 32000}}},
                    {'tiers': {'expert': {'timeout_seconds': 301}}}, {'tiers': {'expert': {'timeout_seconds': 90}}},
                    {'tiers': {'expert': {'tools': True}}}, {'truncated_replies': 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                claude_generation.validate(bad)

    def test_tier_applies_only_to_claude_and_known_difficulty(self):
        self.assertEqual(claude_generation.tier(SETTING, 'claude-fable-5-1', 'expert'),
                         {'effort': 'xhigh', 'max_tokens': 32000, 'timeout_seconds': 300})
        self.assertEqual(claude_generation.tier(SETTING, 'google/gemini-3-pro', 'expert'), {})
        self.assertEqual(claude_generation.tier(SETTING, 'claude-fable-5-1', None), {})
        self.assertEqual(claude_generation.tier(SETTING, 'claude-fable-5-1', 'impossible'), {})

    def test_effort_steps_down_or_is_omitted_for_older_models(self):
        self.assertEqual(claude_generation.tier(SETTING, 'claude-opus-4-6', 'expert')['effort'], 'high')
        self.assertEqual(claude_generation.tier(SETTING, 'claude-opus-5-5', 'expert')['effort'], 'xhigh')
        self.assertEqual(claude_generation.tier(SETTING, 'claude-haiku-5-5', 'standard')['effort'], 'medium')
        for old in ('claude-haiku-4-5@20251001', 'claude-sonnet-4-5@20250929', 'claude-unknown-9'):
            self.assertNotIn('effort', claude_generation.tier(SETTING, old, 'expert'))

    def test_request_body_keeps_existing_format(self):
        wire = claude_generation.apply({'output_config': {'format': {'type': 'json_schema'}}}, {'effort': 'high'})
        self.assertEqual(wire['thinking'], {'type': 'adaptive'})
        self.assertEqual(wire['output_config'], {'format': {'type': 'json_schema'}, 'effort': 'high'})
        self.assertEqual(claude_generation.apply({}, {'max_tokens': 16000}), {})

    def test_difficulty_read_only_from_route(self):
        self.assertEqual(claude_generation.difficulty_of(route('expert')), 'expert')
        for value in (route(), route('impossible'), 'guduu-platform', 'other.' + route('expert').split('.', 1)[1], 7):
            self.assertIsNone(claude_generation.difficulty_of(value))

    def test_notice_fits_text_bound(self):
        clipped = claude_generation.clip('x' * 20000)
        self.assertEqual(len(clipped), 16000)
        self.assertTrue(clipped.endswith(claude_generation.NOTICE))








class JudgmentTests(unittest.TestCase):
    def test_unavailable_advice_is_not_treated_as_easy(self):
        value = conversation_judgment.unavailable()
        self.assertTrue(conversation_judgment.valid(value))
        self.assertEqual((value['intent'], value['difficulty']), ('reply', 'complex'))
        self.assertEqual(conversation_judgment.fallback()['difficulty'], 'standard')
        for name in ('guduu_personal/chat/routes.py', 'channel_worker.py'):
            self.assertIn('conversation_judgment.unavailable()', (HERE / name).read_text())


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        class Provider:
            def __init__(self, settings):
                self.settings, self.client = settings, SimpleNamespace(api_key='test', _client=SimpleNamespace(), base_url='https://fixture.invalid/v1', timeout=settings.timeout)
            async def ask(self, messages, **kwargs):
                return SimpleNamespace(content='complete', tool_calls=None, usage={})
        self.scope = functions('runtime.py', ('error_usage', 'SingleCall'), {'OpenAIChatLLM': Provider, 'asyncio': asyncio})
        self.meter = Mock()
        self.meter.dispatch_key.return_value = None
        self.message = [SimpleNamespace(model_dump=lambda **k: {'role': 'user', 'content': 'x'})]

    def ask(self, maximum, **kwargs):
        call = self.scope['SingleCall'](SimpleNamespace(max_tokens=maximum, timeout=100, model='m'), meter=self.meter, generation_limits=True, **kwargs)
        asyncio.run(call._ask(self.message))
        return call

    def test_larger_hold_falls_back_once_when_budget_is_short(self):
        self.meter.reserve.side_effect = [RuntimeError('MODEL_BUDGET_EXCEEDED'), 8192]
        call = self.ask(32000)
        self.assertEqual([c.args[1] for c in self.meter.reserve.call_args_list], [32000, 8192])
        self.assertEqual(call.settings.max_tokens, 8192)
        self.meter.dispatch.assert_called_once()

    def test_other_refusals_and_ordinary_bound_are_not_retried(self):
        for maximum, error in ((32000, 'MODEL_SUBSCRIPTION_REQUIRED'), (8192, 'MODEL_BUDGET_EXCEEDED')):
            self.meter.reset_mock()
            self.meter.reserve.side_effect = RuntimeError(error)
            with self.assertRaises(RuntimeError):
                self.ask(maximum)
            self.assertEqual(self.meter.reserve.call_count, 1)
            self.meter.dispatch.assert_not_called()

    def test_final_route_updates_sdk_and_outer_deadline(self):
        self.meter.reserve.return_value = None
        for seconds, maximum in ((300, 32000), (180, 16000)):
            final = lambda rows: {'model': 'expert', 'key': 'k', '_meter': self.meter,
                                  '_output_limit': maximum, '_response_timeout': seconds}
            before = time.monotonic()
            call = self.ask(8192, final_route=final)
            self.assertEqual(call.settings.timeout, seconds + 10)
            self.assertEqual(call.client.timeout, seconds + 10)
            self.assertGreaterEqual(call.response_deadline, before + seconds + 20)
            self.assertLess(call.response_deadline, time.monotonic() + seconds + 21)

    def test_channel_keeps_its_limits_after_final_routing(self):
        self.meter.reserve.return_value = None
        for maximum in (2048, 4096):
            final = lambda rows: {'model': 'expert', 'key': 'k', '_meter': self.meter,
                                  '_output_limit': 32000, '_response_timeout': 300}
            call = self.scope['SingleCall'](SimpleNamespace(max_tokens=maximum, timeout=45, model='m'),
                                            meter=self.meter, final_route=final)
            asyncio.run(call._ask(self.message))
            self.assertEqual(call.settings.max_tokens, maximum)
            self.assertEqual(call.client.timeout, 45)
            self.assertIsNone(call.response_deadline)
            self.assertEqual(self.meter.reserve.call_args.args[1], maximum)

    def test_final_route_can_reduce_a_previous_tier_deadline(self):
        self.meter.reserve.return_value = None
        final = lambda rows: {'model': 'ordinary', 'key': 'k', '_meter': self.meter}
        call = self.ask(32000, final_route=final)
        self.assertEqual((call.settings.max_tokens, call.settings.timeout, call.client.timeout), (8192, 100, 100))

    def test_final_route_never_carries_a_larger_bound_to_another_model(self):
        self.meter.reserve.return_value = None
        final = lambda rows: {'model': 'other', 'key': 'k', '_meter': self.meter}
        self.assertEqual(self.ask(32000, final_route=final).settings.max_tokens, 8192)
        final = lambda rows: {'model': 'other', 'key': 'k', '_meter': self.meter, '_output_limit': 16000}
        self.assertEqual(self.ask(32000, final_route=final).settings.max_tokens, 16000)


if __name__ == '__main__':
    unittest.main()
