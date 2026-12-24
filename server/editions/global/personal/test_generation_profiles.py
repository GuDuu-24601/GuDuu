# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Channel tiers, Gemini tiers, longer replies and the localized notice: offline only."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import claude_generation
from terminal_stream import ModelStream
import test_claude_generation as base

SETTING = {**base.SETTING,
           'tiers': {**base.SETTING['tiers'],
                     'expert': {'effort': 'xhigh', 'max_tokens': 32000, 'timeout_seconds': 300, 'reply_characters': 32000}},
           'channel_tiers': {'expert': {'effort': 'high', 'max_tokens': 16000, 'timeout_seconds': 120}},
           'google_models': True}


def route(difficulty, profile=None):
    token = base.route(difficulty)
    if profile is None:
        return token
    prefix, encoded, signature = token.split('.')
    value = json.loads(base.base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)))
    value['profile'] = profile
    return prefix + '.' + base.base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=') + '.' + signature


class SettingTests(unittest.TestCase):
    def test_profiles_use_separate_tables(self):
        private = claude_generation.tier(SETTING, 'claude-fable-5-1', 'expert', 'private_dialogue')
        channel = claude_generation.tier(SETTING, 'claude-fable-5-1', 'expert', 'channel_dialogue')
        self.assertEqual((private['max_tokens'], channel['max_tokens']), (32000, 16000))
        self.assertEqual(claude_generation.tier(SETTING, 'claude-fable-5-1', 'complex', 'channel_dialogue'), {})
        self.assertEqual(claude_generation.tier(SETTING, 'claude-fable-5-1', 'expert', 'terminal'), {})
        self.assertEqual(claude_generation.tier(base.SETTING, 'claude-fable-5-1', 'expert', 'channel_dialogue'), {})

    def test_profile_is_read_from_the_route_and_defaults_to_private(self):
        self.assertEqual(claude_generation.profile_of(route('expert')), 'private_dialogue')
        self.assertEqual(claude_generation.profile_of(route('expert', 'channel_dialogue')), 'channel_dialogue')
        self.assertIsNone(claude_generation.profile_of(route('expert', 'terminal')))
        self.assertIsNone(claude_generation.profile_of('guduu-platform'))

    def test_invalid_additions_refused(self):
        tier = {'max_tokens': 16000, 'timeout_seconds': 120}
        for bad in ({'channel_tiers': {'hard': {}}}, {'google_models': 1},
                    {'channel_tiers': {'expert': {**tier, 'reply_characters': 32000}}},
                    {'tiers': {'expert': {**tier, 'reply_characters': 16000}}},
                    {'tiers': {'expert': {**tier, 'reply_characters': 32001}}},
                    {'tiers': {'expert': {'effort': 'high', 'reply_characters': 32000}}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                claude_generation.validate(bad)

    def test_gemini_needs_opt_in_and_maps_effort(self):
        self.assertEqual(claude_generation.tier(base.SETTING, 'google/gemini-3-pro', 'expert'), {})
        chosen = claude_generation.tier(SETTING, 'google/gemini-3-pro', 'expert')
        self.assertEqual((chosen['effort'], chosen['max_tokens']), ('high', 32000))
        self.assertEqual(claude_generation.tier(SETTING, 'example-chat', 'expert'), {})
        wire = claude_generation.apply({'model': 'google/gemini-3-pro', 'max_tokens': 32000}, chosen)
        self.assertEqual(wire['reasoning_effort'], 'high')
        self.assertNotIn('thinking', wire)
        claude = claude_generation.apply({'anthropic_version': 'vertex-2023-10-16', 'max_tokens': 1}, {'effort': 'high'})
        self.assertNotIn('reasoning_effort', claude)

    def test_notice_follows_reply_language(self):
        chinese = ''.join(chr(0x4e00 + index) for index in range(80))  # synthetic ideographs
        self.assertTrue(claude_generation.clip(chinese).endswith(claude_generation.NOTICE_ZH))
        self.assertTrue(claude_generation.clip('An English answer. ' * 20).endswith(claude_generation.NOTICE))
        japanese = chr(0x3042) * 10 + ''.join(chr(0x4e00 + index) for index in range(80))  # kana plus ideographs
        self.assertTrue(claude_generation.clip(japanese).endswith(claude_generation.NOTICE))
        self.assertEqual(len(claude_generation.clip(chr(0x4e00) * 40000, 32000)), 32000)


class StreamTests(unittest.TestCase):
    def test_openai_stream_reports_a_clipped_reply_as_cut(self):
        stream = ModelStream(False, lambda _: None, True, 20)
        stream.feed(json.dumps({'id': 'r', 'choices': [{'delta': {'content': 'x' * 30}, 'finish_reason': 'stop'}]}))
        stream.feed(json.dumps({'choices': [], 'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}))
        stream.feed('[DONE]')
        choice = stream.result()['choices'][0]
        self.assertEqual((choice['finish_reason'], len(choice['message']['content'])), ('length', 20))

    def test_wider_limit_is_explicit(self):
        with self.assertRaises(ValueError):
            ModelStream(False, lambda _: None).feed(json.dumps({'choices': [{'delta': {'content': 'x' * 16001}}]}))
        ModelStream(False, lambda _: None, False, 32000).feed(json.dumps({'choices': [{'delta': {'content': 'x' * 32000}}]}))






class RuntimeTests(unittest.TestCase):
    setUp = base.RuntimeTests.setUp

    def test_channel_final_route_takes_its_tier_or_its_own_ordinary_limits(self):
        self.meter.reserve.return_value = None
        tier = lambda rows: {'model': 'expert', 'key': 'k', '_meter': self.meter, '_output_limit': 16000, '_response_timeout': 120}
        plain = lambda rows: {'model': 'other', 'key': 'k', '_meter': self.meter}
        for final, expected in ((tier, (16000, 130)), (plain, (2048, 45))):
            call = self.scope['SingleCall'](SimpleNamespace(max_tokens=16000, timeout=130, model='m'),
                                            meter=self.meter, final_route=final, generation_limits=(2048, 45))
            asyncio.run(call._ask(self.message))
            self.assertEqual((call.settings.max_tokens, call.client.timeout), expected)
            self.assertEqual(call.reply_limit, 16000)

    def test_private_reply_limit_follows_the_final_route(self):
        self.meter.reserve.return_value = None
        final = lambda rows: {'model': 'expert', 'key': 'k', '_meter': self.meter, '_output_limit': 32000,
                              '_response_timeout': 300, '_reply_limit': 32000}
        call = self.scope['SingleCall'](SimpleNamespace(max_tokens=8192, timeout=100, model='m'),
                                        meter=self.meter, final_route=final, generation_limits=True)
        asyncio.run(call._ask(self.message))
        self.assertEqual(call.reply_limit, 32000)


if __name__ == '__main__':
    unittest.main()
