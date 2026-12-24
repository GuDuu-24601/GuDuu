# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Dispatch preserves request authentication and revision boundaries."""
import unittest
from unittest.mock import patch, Mock
import test_sessions as fixture
from guduu_personal.execution import chat_dispatch


class Boundaries(unittest.TestCase):
    def setUp(self):
        fixture.Sessions.setUp(self)

    def call(self, *args, **kwargs):
        return fixture.Sessions.call(self, *args, **kwargs)

    def test_invalid_origin_and_missing_revision_never_reach_feature(self):
        with patch.object(chat_dispatch, 'feature_handler') as resolve:
            result = self.call({'action': 'goal_automation'})
            self.assertEqual(result.status_code, 400)
            with fixture.service.app.test_client() as client:
                result = client.post('/personal-ai/api/v1/chat', json={'action':'goal_automation','revision':''}, headers={'Origin':'https://foreign.invalid'})
            self.assertEqual(result.status_code, 403)
            resolve.assert_not_called()

    def test_authenticated_actor_and_exact_body_reach_existing_handler_after_renewal(self):
        service = fixture.service
        body = {'action':'goal_automation','revision':'fixture','goal':'fixture'}
        order = []
        def handler(app, actor, received):
            self.assertIs(app, service)
            self.assertEqual(actor, 'one')
            self.assertEqual(received, body)
            order.append('handler')
            return {'goal_automation': {'fixture': True}}
        with patch.object(service.github_connection, 'renew', side_effect=lambda *args:order.append('renew')), patch.object(service.goal_automation, 'approve', side_effect=handler):
            result = self.call(body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(order, ['renew','handler'])

    def test_unrecognized_or_non_string_action_does_not_import_a_handler(self):
        with patch.object(chat_dispatch, 'import_module') as load:
            for value in (None, {}, [], 'send', 'unknown_action', '__import__'):
                self.assertIsNone(chat_dispatch.feature_handler(value))
            load.assert_not_called()

    def test_session_route_is_authenticated_and_follows_renewal(self):
        body={'action':'room_memory_status','revision':'fixture','room':'!fixture:test'}
        order=[]
        def handler(app,actor,received):
            self.assertIs(app,fixture.service)
            self.assertEqual(actor,'one');self.assertEqual(received,body)
            order.append('handler');return {'fixture':True}
        with patch.object(fixture.service.github_connection,'renew',side_effect=lambda *a:order.append('renew')),patch.object(chat_dispatch,'session_handler',return_value=handler):
            self.assertEqual(self.call(body).status_code,200)
        self.assertEqual(order,['renew','handler'])

    def test_session_dispatch_is_closed_to_unregistered_modules(self):
        with patch.object(chat_dispatch,'import_module') as load:
            for value in (None,{},[],['room_memory_status'],'__import__','send'):
                self.assertIsNone(chat_dispatch.session_handler(value))
            load.assert_not_called()
        for prefix,name in chat_dispatch.SESSION_PREFIXES:
            handler=Mock()
            with patch.object(chat_dispatch,'import_module',return_value=Mock(handle=handler)) as load:
                self.assertIs(chat_dispatch.session_handler(prefix+'status'),handler)
                load.assert_called_once_with(name)

    def test_legacy_runtime_does_not_enable_room_memory(self):
        with patch.object(chat_dispatch,'import_module') as load:
            self.assertIsNone(chat_dispatch.session_handler('room_memory_status',include_room_memory=False))
            load.assert_not_called()

    def test_identity_label_does_not_renew_or_start_a_model(self):
        service = fixture.service
        with patch.object(service.github_connection, 'renew') as renew, patch.object(
                service, 'generate') as generate:
            result = self.call({'action': 'identity_label', 'revision': ''})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.get_json(), {'name': 'GuDuu'})
        renew.assert_not_called()
        generate.assert_not_called()

    def test_stale_account_revision_cannot_change_settings(self):
        service = fixture.service
        state = self.call().get_json()
        with patch.object(service, 'save') as save:
            result = self.call({'action': 'settings', 'revision': 'stale',
                                'enabled': False, 'source': 'platform'})
        self.assertEqual(result.status_code, 409)
        save.assert_not_called()
        self.assertEqual(self.call().get_json()['revision'], state['revision'])
