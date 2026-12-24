# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from guduu_personal.billing import task_budget
from guduu_personal.execution import execution_trace
from guduu_personal.privacy import ordinary_turn
from guduu_personal.privacy import privacy_boundary as boundary
from guduu_personal.privacy import privacy_memory_transport as memory
from guduu_personal.privacy import privacy_tasks as tasks

ENDPOINT = 'https://admin.example.invalid/api/oem-nodes/node-a/personal-dialogue/v1'
URL = ENDPOINT + '/chat/completions'


class OrdinaryTurnTests(unittest.TestCase):
    """Owner decision 2026-12-10: an ordinary question raises no per-step privacy card."""

    def setUp(self):
        env = patch.dict(os.environ, {'GUDUU_REQUIRE_LOCAL_PRIVACY': '1', 'PERSONAL_PLATFORM_ENDPOINT': ENDPOINT,
                                      'GUDUU_PRIVACY_GATEWAY_TOKEN_FILE': 'synthetic', 'PERSONAL_UNIFIED_USAGE': '0'})
        env.start(); self.addCleanup(env.stop)
        self.host = SimpleNamespace(ROOT='/fixture')
        token = task_budget.begin(self.host, 'owner', 'turn'); self.addCleanup(task_budget.end, token)
        boundary.bind_actor('owner', '/fixture'); self.addCleanup(boundary.clear_scope)
        self.gateway = patch.object(boundary, 'gateway', side_effect=AssertionError('gateway must not be called'))
        self.gateway.start(); self.addCleanup(self.gateway.stop)
        admission = patch.object(boundary, 'require_provider_admission'); admission.start(); self.addCleanup(admission.stop)
        self.headers = {'Authorization': 'Bearer synthetic'}
        self.payload = {'model': 'judge', 'messages': [{'role': 'system', 'content': 'classify'},
                                                       {'role': 'user', 'content': '我想調整 App 外觀'}],
                        'max_tokens': 400, 'stream': False}

    def turn(self, actor='owner', task='turn'):
        token = execution_trace.begin(self.host, actor, task)
        self.addCleanup(execution_trace.end, token)

    def test_judgment_call_in_turn_needs_no_card_or_gateway(self):
        self.turn()
        self.assertEqual(tasks.preflight(URL, self.headers, self.payload)['messages'], self.payload['messages'])
        request = httpx.Request('POST', URL, headers=self.headers, json=self.payload)
        self.assertIs(boundary.protect(request), request)

    def test_without_turn_the_same_call_still_pauses_for_review(self):
        self.gateway.stop()
        card = {'schema': 'sovereign-egress-v1', 'id': 'r', 'scope': None, 'target': URL, 'expires_at': 1,
                'review_required': True, 'cloud_sent': False}
        def gateway(op, body):
            import hashlib
            raw = json.dumps(body['payload'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            return {**card, 'scope': body['scope'], 'payload': body['payload'],
                    'digest': hashlib.sha256(raw.encode()).hexdigest()}
        with patch.object(boundary, 'gateway', side_effect=gateway), \
                patch.object(task_budget, 'checkpoint', return_value=None):
            with self.assertRaises(tasks.PrivacyPause):
                tasks.preflight(URL, self.headers, self.payload)

    def test_other_task_actor_or_background_is_not_covered(self):
        self.turn(task='other')
        self.assertFalse(ordinary_turn.covers(URL, self.payload))
        self.turn(actor='someone-else')
        self.assertFalse(ordinary_turn.covers(URL, self.payload))
        self.turn()
        background = task_budget.background_scope.set(True)
        self.addCleanup(task_budget.background_scope.reset, background)
        self.assertFalse(ordinary_turn.covers(URL, self.payload))

    def test_web_search_media_tools_and_other_endpoints_keep_review(self):
        self.turn()
        cases = [
            (URL, {**self.payload, 'web_search': 'auto'}),
            (URL, {**self.payload, 'tools': []}),
            (URL, {**self.payload, 'messages': [{'role': 'user', 'content': [
                {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AA'}}]}]}),
            (URL, {**self.payload, 'stream': True}),
            ('https://provider.example.invalid/v1/chat/completions', self.payload),
            (ENDPOINT + '/embeddings', self.payload),
        ]
        for url, payload in cases:
            with self.subTest(url=url, keys=sorted(payload)):
                self.assertFalse(ordinary_turn.covers(url, payload))

    def test_main_answer_keeps_its_redacted_send_path(self):
        self.turn()
        with patch('guduu_personal.channel.main_chat_send.matches', return_value=True):
            self.assertFalse(ordinary_turn.covers(URL, self.payload))

    def _memory(self, operation, suffix, method='POST'):
        base = ENDPOINT.removesuffix('/personal-dialogue/v1') + '/memory'
        url = base + '/v1/default/banks/guduu-fixture' + suffix
        body = {'query': '外觀'} if method == 'POST' else None
        request = httpx.Request(method, url, headers={'authorization': 'Bearer synthetic'},
                                **({'json': body} if body is not None else {}))
        return base, url, body, request

    def test_memory_recall_in_turn_passes_without_card(self):
        self.turn()
        base, url, body, request = self._memory('recall', '/memories/recall')
        with patch('guduu_personal.privacy.privacy_pairing.required', return_value=True), \
                memory.index_request('owner', base, url, 'POST', '/memories/recall', body):
            final = memory.protect(request)
        self.assertEqual(str(final.url), url)
        self.assertEqual(json.loads(final.content), body)
        self.assertEqual(final.headers['authorization'], 'Bearer synthetic')

    def test_memory_delete_and_out_of_turn_recall_still_review(self):
        base, url, body, request = self._memory('recall', '/memories/recall')
        with patch('guduu_personal.privacy.privacy_pairing.required', return_value=True), \
                patch.object(tasks, 'preflight_body', side_effect=tasks.PrivacyPause({'id': 'card'})), \
                memory.index_request('owner', base, url, 'POST', '/memories/recall', body):
            with self.assertRaises(tasks.PrivacyPause):
                memory.protect(request)
        self.turn()
        self.assertTrue(ordinary_turn.covers_memory('owner', 'recall'))
        self.assertTrue(ordinary_turn.covers_memory('owner', 'retain'))
        self.assertFalse(ordinary_turn.covers_memory('owner', 'delete'))
        self.assertFalse(ordinary_turn.covers_memory('someone-else', 'recall'))


if __name__ == '__main__':
    unittest.main()
