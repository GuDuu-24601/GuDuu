# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Core-release gates use isolated accounts and never perform external requests."""
import guduu_personal.domain_imports as importlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guduu_personal.catalog import launch_policy as policy
from guduu_personal.catalog import capability_catalog as catalog
import test_sessions as fixture


class Policy(unittest.TestCase):
    def test_unknown_profile_and_invalid_manifest_fail_closed(self):
        with self.assertRaisesRegex(RuntimeError, 'LAUNCH_PROFILE_INVALID'):
            with policy.using('typo'):
                pass
        original = json.loads((policy.ROOT / 'personal-v1.json').read_text())
        for value in (['*'], ['send', 'send'], None):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                data = dict(original, actions=value)
                Path(temp, 'personal-v1.json').write_text(json.dumps(data))
                policy._load.cache_clear()
                with patch.object(policy, 'ROOT', Path(temp)), self.assertRaisesRegex(RuntimeError, 'LAUNCH_MANIFEST_INVALID'):
                    with policy.using('personal-v1'):
                        pass
        policy._load.cache_clear()

    def test_core_catalog_and_prompt_exclude_deferred_even_from_stale_catalog(self):
        old = catalog.project({'enabled': True})
        with policy.using('personal-v1'):
            view = catalog.project({'enabled': True, 'launch_profile': 'development'})
            ids = {v['id'] for v in view['items']}
            self.assertTrue({'main_chat_send', 'memory', 'goals', 'tasks', 'library', 'reminders', 'files', 'usage', 'privacy.device_pairing'} <= ids)
            self.assertEqual(ids, set(policy.policy()['capabilities']))
            for deferred in ('gmail.read', 'cloud.command', 'terminal.local', 'device.connectors', 'privacy.av_preview'):
                self.assertNotIn(deferred, ids)
                self.assertNotIn('"' + deferred + '"', catalog.prompt(old))
            self.assertFalse(any(v.startswith('planned.') for v in ids))
            self.assertEqual(view['release']['profile'], 'personal-v1')
            self.assertTrue(all(v['state'] == 'account_disabled' for v in catalog.project({'enabled': False})['items']))

    def test_provider_and_mcp_sinks_reject_before_network(self):
        with policy.using('personal-v1'):
            for name in ('google', 'github', 'slack', 'notion', 'dropbox', 'x'):
                module = importlib.import_module(name + '_connection')
                with self.subTest(provider=name), self.assertRaisesRegex(module.Unavailable, policy.ERROR):
                    module.call('POST', 'https://invalid.example/')
            from guduu_personal.connectors import mcp_connections
            client = Mock()
            with self.assertRaisesRegex(mcp_connections.Unavailable, policy.ERROR):
                mcp_connections.rpc(client, 'tools/call', {}, {})
            client.stream.assert_not_called()
            from guduu_personal.terminal import cloud_coding
            with self.assertRaisesRegex(ValueError, policy.ERROR):
                cloud_coding.rpc({})

    def test_retained_goal_operations_and_workers_cannot_dispatch(self):
        from guduu_personal.goals import goal_operations
        from guduu_personal.connectors import scheduled_writes
        from guduu_personal.connectors import connector_writes
        host = Mock()
        with policy.using('personal-v1'):
            op = {'name': 'cloud.command', 'arguments': {}, 'acceptance': 'review'}
            self.assertFalse(goal_operations.valid(op))
            for run in (lambda: goal_operations.binding(host, 'owner', op),
                        lambda: goal_operations.run(host, 'owner', op, 'id', 'binding')):
                with self.assertRaisesRegex(ValueError, policy.ERROR):
                    run()
            self.assertEqual(connector_writes.tick(host), 0)
            host.database.assert_not_called()

    def test_planner_and_snapshot_operation_catalogues_are_filtered(self):
        from guduu_personal.goals import goal_operations
        from guduu_personal.goals import goal_planning
        with policy.using('personal-v1'):
            self.assertEqual(set(goal_operations.catalogue()), {'runtime.wait'})
            self.assertFalse(goal_planning.requests_connector_plan('Make a plan for my approval to read gmail and slack'))


    def test_enterprise_finance_route_not_mounted(self):
        from guduu_personal.billing import finance_admin
        from flask import Flask
        app = Flask(__name__)
        with policy.using('personal-v1'):
            finance_admin.mount(app, None, None, None)
        self.assertNotIn(finance_admin.PATH, {r.rule for r in app.url_map.iter_rules()})

    def test_direct_write_sinks_cannot_bypass_profile(self):
        from guduu_personal.connectors import gmail_outbox
        from guduu_personal.connectors import github_write
        from guduu_personal.connectors import document_writes
        with policy.using('personal-v1'):
            calls = (
                lambda: gmail_outbox.dispatch('fixture', 'payload'),
                lambda: gmail_outbox.original_message('fixture', 'a' * 16),
                lambda: github_write.create_issue('fixture', 'owner/repo', 'title', 'body'),
                lambda: document_writes.request('PATCH', 'https://api.notion.com/v1/blocks/' + 'a' * 36 + '/children', 'fixture'),
            )
            for call in calls:
                with self.subTest(call=call), self.assertRaisesRegex(Exception, policy.ERROR):
                    call()

    def test_nested_feature_command_cannot_bypass_gate(self):
        from guduu_personal.catalog import feature_cards
        with policy.using('personal-v1'), self.assertRaisesRegex(fixture.service.Rejected, policy.ERROR):
            feature_cards.validate(fixture.service, {'operation': 'interest_tag_feed', 'section': 'personal', 'id': 'topic', 'enabled': True})

    def test_development_preserves_existing_scope(self):
        with policy.using('development'):
            self.assertTrue(policy.allowed('connectors', 'google'))
            self.assertTrue(policy.stripe_enabled())
            self.assertIn('gmail.read', {v['id'] for v in catalog.project({'enabled': True})['items']})


    def test_images_package_profile_and_guide(self):
        root = Path(__file__).resolve().parents[5]
        for path in (root / 'distro/personal-api/Dockerfile', (Path(__file__).resolve().parents[2] / 'Dockerfile')):
            self.assertIn('COPY editions/global/personal/launch /app/launch', path.read_text())
        self.assertTrue((policy.ROOT / 'personal-v1-guide.md').is_file())


class CoreAPI(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state
    post = fixture.Sessions.post

    def setUp(self):
        fixture.Sessions.setUp(self)
        self.enterContext(policy.using('personal-v1'))

    def test_get_does_not_refresh_deferred_provider(self):
        with patch.object(fixture.service.github_connection, 'renew') as renew:
            self.assertEqual(self.call().status_code, 200)
            renew.assert_not_called()

    def test_deferred_actions_reject_without_changing_account(self):
        before = self.state()
        for action in ('google_start', 'github_start', 'mcp_start', 'gmail_send', 'connector_write_confirm', 'external_feed', 'checkout', 'privacy_av_attach'):
            with self.subTest(action=action):
                result = self.call({'action': action, 'revision': before['revision']})
                self.assertEqual(result.status_code, 403, result.json)
                self.assertEqual(result.json['error'], policy.ERROR)
        self.assertEqual(self.state()['revision'], before['revision'])

    def test_every_excluded_catalog_action_is_rejected(self):
        with policy.using('development'):
            full = catalog.project({'enabled': True})
        released = set(policy.policy()['actions'])
        excluded = {a for item in full['items'] for a in item.get('actions', [])} - released
        self.assertGreater(len(excluded), 30)
        for action in sorted(excluded):
            with self.subTest(action=action):
                result = self.call({'action': action, 'revision': ''})
                self.assertEqual((result.status_code, result.json['error']), (403, policy.ERROR))

    def test_explicit_deferred_lookup_has_no_recovery_link(self):
        result = self.call({'action': 'capability_catalog', 'ids': ['goals', 'gmail.read']})
        self.assertEqual(result.status_code, 200, result.json)
        row = next(v for v in result.json['capability_catalog']['items'] if v['id'] == 'gmail.read')
        self.assertEqual(row['state'], 'not_released')
        self.assertEqual(row['actions'], [])
        self.assertNotIn('recovery', row)

    def test_core_chat_reaches_model_and_catalog_is_filtered(self):
        state = self.state()
        prompts = []
        async def generate(*args, **kwargs):
            prompts.append(kwargs['cooperation_prompt'])
            return 'Core response', {}
        with patch.object(fixture.service, 'generate', generate):
            result = self.post('send', state, thread=state['thread'], id='d' * 32, text='Help me plan today', consent=True)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(result.json['turns'][0]['reply'], 'Core response')
        self.assertIn('Core personal assistant release', prompts[0])
        self.assertNotIn('"gmail.read"', prompts[0])

    def test_ai_data_agreement_can_be_given_and_withdrawn(self):
        # The App asks for this before the first Main AI message, so a release
        # without it could never answer anyone.
        state = self.state()
        notice = state['ai_data_notice']
        self.assertFalse(notice['accepted'])
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                result = self.post('ai_data_consent', state, accepted=accepted,
                                   policy_version=notice['policy_version'])
                self.assertEqual(result.status_code, 200, result.json)
                state = result.json
                self.assertIs(state['ai_data_notice']['accepted'], accepted)

    def test_core_memory_setting_still_uses_existing_revision_and_consent(self):
        state = self.state()
        result = self.post('memory_preferences', state, enabled=True)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertNotEqual(self.state()['revision'], state['revision'])

    def test_core_feature_state_and_nested_deferred_command(self):
        state = self.state()
        result = self.post('feature_card_state', state, feature='library')
        self.assertEqual(result.status_code, 200, result.json)
        result = self.post('feature_card_apply', state, token='stale', consent=True,
                           command={'operation': 'interest_tag_feed', 'section': 'personal', 'id': 'x', 'enabled': True})
        self.assertEqual((result.status_code, result.json['error']), (403, policy.ERROR))

    def test_read_tools_do_not_offer_connector_or_feed_operations(self):
        from guduu_personal.search.authorized_read_tools import Reads
        state = self.state()
        reads = Reads(fixture.service, 'one', 'a' * 32, state['thread'], {})
        with fixture.service.app.test_request_context('/'):
            names = {v.name for v in reads.tools({})}
        self.assertIn('task_list', names)
        self.assertIn('public_page_read', names)
        self.assertTrue(names <= set(policy.policy()['dialogue_tools']))
