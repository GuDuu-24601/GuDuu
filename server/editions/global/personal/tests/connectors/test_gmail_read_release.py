# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional Gmail reading: isolated accounts, provider replaced, no external request."""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

import httpx

from guduu_personal.catalog import capability_catalog as catalog, launch_policy as policy
from guduu_personal.connectors import (connection_tasks, connector_tools, connector_writes, gmail_outbox, google_connection as google,
                                       google_workspace, mail_models, scheduled_writes)
from guduu_personal.context import conversation_connections, conversation_judgment
import test_connection_tasks as tasks_fixture
import test_sessions as fixture

CONFIG = {'client_id': '1-a.apps.googleusercontent.com', 'client_secret': 'fixture-secret', 'redirect_uri': 'https://app.guduu.co' + google.CALLBACK}
MESSAGES = 'https://gmail.googleapis.com/gmail/v1/users/me/messages'


def account(*scopes):
    return {'google_connection': {'client': CONFIG['client_id'], 'refresh_token': 'fixture-refresh', 'access_token': 'fixture-access',
                                  'expires': time.time() + 3600, 'scopes': list(scopes), 'generation': 'g', 'email': 'owner@example.com'}}


class Options(unittest.TestCase):
    def test_default_release_is_unchanged_and_unknown_options_stop(self):
        with policy.using('personal-v1'):
            self.assertEqual((policy.policy()['connectors'], policy.policy()['services'], policy.options()), ([], [], ()))
            self.assertNotIn('gmail.read', policy.policy()['capabilities'])
        with policy.using('personal-v1', ('gmail-read',)):
            self.assertIn('read\nentry is in the current catalog', catalog.feature_guide())
            self.assertEqual(policy.summary()['options'], ['gmail-read'])
        for bad in (('gmail-send',), ('gmail-read', 'gmail-read'), ('',)):
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, 'LAUNCH_OPTIONS_INVALID'):
                with policy.using('personal-v1', bad):
                    pass

    def test_operator_setting_is_checked_at_startup(self):
        code = "import test_sessions; from guduu_personal.catalog import launch_policy as p; print(p.options(), p.service_allowed('gmail'))"
        for value, good in (('', True), ('gmail-read', True), ('gmail-red', False), ('gmail-read,', False)):
            with self.subTest(value=value):
                result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=30,
                                        env={**os.environ, 'PERSONAL_LAUNCH_PROFILE': 'personal-v1', 'PERSONAL_LAUNCH_OPTIONS': value})
                self.assertEqual(result.returncode == 0, good, result.stderr)
                if good:
                    self.assertIn(str(bool(value)), result.stdout)


class ReadOnlyGmail(unittest.TestCase):
    def setUp(self):
        self.enterContext(policy.using('personal-v1', ('gmail-read',)))
        self.enterContext(patch.object(google, 'config', lambda: CONFIG))

    def test_only_gmail_reading_is_released(self):
        self.assertEqual([s for s in connector_tools.SERVICES if policy.service_allowed(s)], ['gmail'])
        for action in ('google_start', 'google_gmail_send_start', 'google_calendar_start', 'google_drive_start', 'google_event_watch',
                       'google_youtube', 'gmail_send', 'gmail_check', 'gmail_schedule', 'connector_write_confirm', 'external_feed'):
            self.assertFalse(policy.allowed('actions', action), action)
        self.assertFalse(policy.allowed('goal_operations', 'gmail.read'))

    def test_earlier_broader_permissions_stay_unused(self):
        state = google.projection(account(*google.SERVICE_SCOPES))
        self.assertEqual(state['capabilities'], ['gmail.messages.read'])
        self.assertTrue(state['gmail_readable'])
        for name in ('youtube_readable', 'gmail_sendable', 'calendar_readable', 'calendar_writeable', 'drive_readable', 'drive_writeable', 'other_services_available'):
            self.assertIs(state[name], False, name)
        self.assertEqual(state['start_actions'], ['google_gmail_start'])
        self.assertFalse(gmail_outbox.connection(account(*google.SERVICE_SCOPES))['sendable'])
        self.assertFalse(google.projection(account(google.SCOPE))['gmail_readable'])

    def test_every_other_google_request_stops_before_the_network(self):
        with patch.object(google.httpx, 'Client') as client:
            for call in (lambda: google.call('GET', 'https://www.googleapis.com/youtube/v3/subscriptions', token='t'),
                         lambda: google_workspace.request('GET', google_workspace.DRIVE + 'files', 't'),
                         lambda: google_workspace.request('POST', google_workspace.DRIVE + 'files', 't'),
                         lambda: google_workspace.request('GET', google_workspace.CALENDAR + 'users/me/calendarList', 't'),
                         lambda: gmail_outbox.dispatch('t', 'raw'), lambda: gmail_outbox.original_message('t', 'a' * 16)):
                with self.assertRaisesRegex(Exception, policy.ERROR):
                    call()
            client.assert_not_called()
            client.side_effect = google.httpx.HTTPError('offline')
            with self.assertRaisesRegex(google.Unavailable, 'GOOGLE_UNAVAILABLE'):
                google.call('GET', MESSAGES, token='t')

    def test_retained_writes_are_not_touched(self):
        host = Mock()
        self.assertEqual(connector_writes.tick(host), 0)
        host.database.assert_not_called()
        db = Mock()
        db.execute.return_value.fetchall.return_value = []
        scheduled_writes.suspend_for_release(host, db)
        self.assertIn("'scheduled','preparing'", db.execute.call_args.args[0])

    def test_status_reports_other_services_as_not_released(self):
        self.assertEqual(connector_tools.status({}, 'drive')['state'], 'not_released')
        self.assertEqual(connector_tools.status(account(google.GMAIL_SCOPE), 'gmail')['state']['gmail_readable'], True)

    def test_requested_services_are_limited_to_gmail(self):
        self.assertEqual(connector_tools.requested({'read_services': ['gmail', 'drive', 'slack'], 'connection': 'x'}), ['gmail'])

    def test_context_describes_reading_only(self):
        prompt, cards = conversation_connections.prepare(None, 'one', {}, 'gmail', defer_reads=True)
        self.assertEqual(cards, [{'provider': 'google', 'service': 'gmail', 'status': 'disconnected', 'action': 'google_gmail_start', 'available': True}])
        self.assertIn('background mail monitoring', prompt)
        self.assertNotIn('YouTube subscriptions', prompt)
        self.assertEqual(conversation_connections.prepare(None, 'one', {}, 'x_status'), ('', []))

    def test_catalog_offers_the_card_and_states_the_limits(self):
        rows = {v['id']: v for v in catalog.project({'enabled': True})['items']}
        self.assertEqual(set(rows), set(policy.policy()['capabilities']))
        self.assertEqual(rows['gmail.read']['recovery']['action'], 'google_gmail_start')
        self.assertIn('No sending', rows['gmail.read']['limits'])


class Unreleased(unittest.TestCase):
    def test_mail_words_do_not_open_a_check_that_cannot_finish(self):
        with policy.using('personal-v1'):
            for judgment in ({}, {'connection': 'gmail'}, {'connection': 'gmail_connect'}, {'read_services': ['gmail']}):
                self.assertEqual(connection_tasks.inbox_request('看看我的郵箱', judgment), 'none')
        with policy.using('personal-v1', ('gmail-read',)):
            self.assertEqual(connection_tasks.inbox_request('看看我的郵箱', {}), 'gmail')
            self.assertEqual(connection_tasks.inbox_request('connect', {'connection': 'gmail_connect'}), 'gmail_connect')
            self.assertEqual(connection_tasks.inbox_request('x', {'connection': 'x'}), 'none')


class Judgment(unittest.TestCase):
    def prompt(self, options, connection='gmail'):
        value = {'intent': 'reply', 'task_type': 'general', 'difficulty': 'standard', 'connection': connection, 'read_services': ['gmail']}
        reply = httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(value)}}]})
        with policy.using('personal-v1', options), patch.object(conversation_judgment.usage_transport, 'post', return_value=reply) as post:
            result = conversation_judgment.choose({}, 'read my mail', [])
        return json.dumps(post.call_args.kwargs['messages']), result

    def test_only_mail_reading_is_described_to_the_router(self):
        closed, _ = self.prompt(())
        self.assertNotIn('may contain only gmail', closed)
        self.assertIn('Set connection=none and read_services=[]', closed)
        text, result = self.prompt(('gmail-read',))
        self.assertIn('may contain only gmail', text)
        for other in ('Set connection=none', 'email_compose', 'youtube, x, notion', 'x_status', 'paying'):
            self.assertNotIn(other, text)
        self.assertEqual((result['connection'], result['read_services']), ('gmail', ['gmail']))


class Api(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state
    post = fixture.Sessions.post

    def setUp(self):
        fixture.Sessions.setUp(self)
        self.enterContext(patch.object(google, 'config', lambda: CONFIG))

    def test_connect_asks_google_for_mail_reading_only(self):
        with policy.using('personal-v1'):
            result = self.post('google_gmail_start', self.state(), consent=True)
            self.assertEqual((result.status_code, result.json['error']), (403, policy.ERROR))
        with policy.using('personal-v1', ('gmail-read',)):
            result = self.post('google_gmail_start', self.state(), consent=True)
            self.assertEqual(result.status_code, 200, result.json)
            from urllib.parse import parse_qs, urlsplit
            query = parse_qs(urlsplit(result.json['authorization_url']).query)
            self.assertEqual(query['scope'], ['openid email ' + google.GMAIL_SCOPE])
            self.assertEqual(self.post('google_gmail_send_start', self.state(), consent=True).status_code, 403)

    def test_event_callbacks_stay_closed(self):
        with policy.using('personal-v1', ('gmail-read',)):
            for source in ('gmail', 'calendar'):
                self.assertEqual(fixture.service.app.test_client().post('/personal-ai/google/events/' + source, json={}).status_code, 403)


class ReleasedMailCheck(tasks_fixture.ConnectionTasks):
    """The whole existing mail check, from chat to summary, inside the core release."""
    def setUp(self):
        self.enterContext(policy.using('personal-v1', ('gmail-read',)))
        super().setUp()

    def test_the_conversation_is_recorded_before_mail_is_read(self):
        root = tasks_fixture.service.ROOT
        self.run_task()
        self.assertFalse(mail_models.marked(root, 'one', self.thread))
        self.readable = True
        seen = []

        def read(*args, **kwargs):
            seen.append(mail_models.marked(root, 'one', self.thread))
            return {'status': 'ready', 'items': [{'id': 'real'}], 'partial': False}
        with patch.object(google, 'gmail_read', side_effect=read):
            self.run_task()
        self.assertEqual(seen, [True])
        self.assertFalse(mail_models.marked(root, 'two', self.thread))
        with patch.object(tasks_fixture.service, 'model_settings', return_value={}) as choose:
            connection_tasks.summarize(tasks_fixture.service, 'one', self.ident)
        self.assertIs(choose.call_args.kwargs['mail_content'], True)

    def test_a_mail_read_during_the_answer_records_the_conversation_first(self):
        host = tasks_fixture.service
        self.readable = True
        reads = host.authorized_read_tools.Reads(host, 'one', self.turn, self.thread, {})
        reads.connector_services = {'gmail'}
        seen = []

        def read(*args, **kwargs):
            seen.append(mail_models.marked(host.ROOT, 'one', self.thread))
            return {'status': 'ready', 'items': []}
        with patch.object(google, 'gmail_read', side_effect=read):
            reads.connection_read({'service': 'gmail'})
        self.assertEqual(seen, [True])

    # These two cover services outside this release.
    test_existing_read_connectors_share_delivery_lifecycle = None
    test_other_connector_missing_grant_does_not_read = None


if __name__ == '__main__':
    unittest.main()
