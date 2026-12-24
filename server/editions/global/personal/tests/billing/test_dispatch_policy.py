# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Replay the same synthetic work without network access, with both billing flags varied."""
import os
import unittest
from itertools import product
from unittest.mock import Mock, patch

from test_sessions import service
from guduu_personal.accounts import dispatch_policy as policy
from guduu_personal.channel import main_chat_send
from guduu_personal.files import image_generation
from guduu_personal.goals import routines
from guduu_personal.memory import task_memory
from guduu_personal.prompts import composer_suggestions, prompt_suggestion


class DispatchParity(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(service, 'OPTIONAL_DISPATCH', frozenset()))
        self.enterContext(patch.object(service.apple_sandbox_usage, 'enabled', return_value=False))
        self.enterContext(patch.object(service.development_tokens, 'enabled', return_value=False))
        self.actor = 'a' * 64

    def test_accounting_never_opts_in_optional_inference(self):
        for weekly, unified in product((False, True), repeat=2):
            with self.subTest(weekly=weekly, unified=unified), patch.object(service, 'WEEKLY_USAGE', weekly), \
                    patch.dict(os.environ, PERSONAL_UNIFIED_USAGE=str(int(unified)),
                               PERSONAL_WEEKLY_USAGE=str(int(weekly))), \
                    patch.object(service, 'platform_settings') as gateway, \
                    patch.object(service, 'model_settings') as resolve:
                self.assertEqual(service.task_budget.enabled(), unified)
                self.assertEqual(service.billing_available(self.actor), weekly)
                self.assertFalse(any(policy.permits(service, f) for f in policy.FEATURES))
                self.assertFalse(service.metering_available(self.actor, 'tools'))
                self.assertEqual(routines.availability(service, self.actor)['state'], 'metering_required')
                body = dict(action='composer_suggestion', revision='', mode='message',
                            workspace='!r', room='!r', event='$e', kind='matrix')
                with self.assertRaises(service.Rejected) as denied:
                    composer_suggestions.handle(service, self.actor, body)
                self.assertIn('SUGGESTION_UNAVAILABLE', str(denied.exception))
                prompt_suggestion.generate_missing(service, self.actor, {}, {}, 'id', 'thread', 'reply')
                with self.assertRaises(service.Rejected) as denied:
                    image_generation.prepare(service, self.actor, 'id', [], 'Draw a tree')
                self.assertIn('IMAGE_UNAVAILABLE', str(denied.exception))
                summarize = Mock()
                with patch.object(task_memory, 'context', return_value={'task':{}}):
                    task_memory.upkeep(service, None, self.actor, 'me', 'bot', '!r', summarize)
                summarize.assert_not_called()
                with patch.object(main_chat_send, 'approved_endpoint', return_value=True), \
                        patch.object(main_chat_send, 'usage_transport') as transport:
                    cfg = {'endpoint':'https://test.invalid', 'model':'fixture'}
                    if weekly:
                        cfg['_meter'] = object()
                    self.assertIsNone(main_chat_send.answer(cfg, [{'role':'user','content':'hello'}],
                                                           self.actor, 'id', None))
                    transport.post.assert_not_called()
                resolve.assert_not_called()
                gateway.assert_not_called()

    def test_dedicated_accounts_do_not_gain_channel_or_image_permissions(self):
        for dedicated in (service.apple_sandbox_usage, service.development_tokens):
            with patch.object(dedicated, 'enabled', return_value=True):
                for weekly in (True, False):
                    with patch.object(service, 'WEEKLY_USAGE', weekly):
                        self.assertTrue(service.metering_available(self.actor))
                        self.assertTrue(service.billing_available(self.actor))
                        self.assertFalse(policy.permits(service, 'channel_replies'))
                        self.assertFalse(policy.permits(service, 'images'))

    def test_operator_grant_is_specific_and_still_requires_meter(self):
        for name in policy.FEATURES:
            with patch.dict(os.environ, PERSONAL_OPTIONAL_DISPATCH=name):
                with patch.object(service, 'OPTIONAL_DISPATCH', policy.configured()):
                    for weekly in (False, True):
                        with patch.object(service, 'WEEKLY_USAGE', weekly):
                            allowed = {f for f in policy.FEATURES if policy.permits(service, f)}
                            self.assertEqual(allowed, {name} if weekly else set())
        for bad in ('', '*', 'composer,typo', 'images,', '1'):
            with patch.dict(os.environ, PERSONAL_OPTIONAL_DISPATCH=bad):
                self.assertEqual(policy.configured(), frozenset())

    def test_channel_replies_stay_off_for_joined_binding(self):
        import channel_worker
        from contextlib import nullcontext
        db = Mock()
        db.execute.return_value.fetchone.return_value = {'document': 'sealed'}
        http = Mock()
        binding = dict(state='joined', user_id='bot', owner='me')
        with patch.object(channel_worker, 'app', service), \
                patch.object(service, 'database', return_value=nullcontext(db)), \
                patch.object(service, 'unseal', return_value=binding), \
                patch.object(channel_worker, 'guard') as guard:
            for weekly, unified in product((False, True), repeat=2):
                with patch.object(service, 'WEEKLY_USAGE', weekly), \
                        patch.dict(os.environ, PERSONAL_UNIFIED_USAGE=str(int(unified))):
                    channel_worker.process(http, self.actor, 'me', 'bot', '!r', {'event_id':'$valid'})
            self.assertEqual(db.execute.call_count, 4)
            guard.assert_not_called()
            http.get.assert_not_called()

    def test_read_only_model_catalog_is_not_a_selection_grant(self):
        from guduu_personal.chat import after_renewal
        body = dict(action='models', revision='r')
        with service.app.test_request_context(), \
                patch.object(service.model_access, 'enabled', return_value=False), \
                patch.object(service, 'snapshot', return_value={}), \
                patch.object(service, 'platform_settings', return_value={}), \
                patch.object(service, 'platform_request', return_value={'models':['fixture']}) as lookup:
            for unified in ('0','1'):
                with patch.dict(os.environ, PERSONAL_UNIFIED_USAGE=unified):
                    response = after_renewal.handle_features(service, self.actor, body, 'models')
                    self.assertEqual(response.json, {'platform_models':['fixture']})
            self.assertEqual([c.args[1] for c in lookup.call_args_list], ['/models','/models'])
