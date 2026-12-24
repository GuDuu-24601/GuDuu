# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Operable cloud browser: steps survive a pause, and one approved request is sent at most once."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from guduu_personal.catalog import launch_policy
from guduu_personal.privacy import privacy_tasks
from guduu_personal.search import cloud_browser as browser, page_render_client as client, public_page_reader as pages

URL = 'https://table.example.com/book'
VIEW = {'state': 'open', 'url': URL, 'title': 'Booking', 'text': 'Book a table', 'typed': [], 'blocked_requests': 0,
        'elements': [{'ref': 'e1', 'kind': 'text', 'name': 'Name', 'value': ''}, {'ref': 'e2', 'kind': 'button', 'name': 'Send request'}]}
REQUEST = {'method': 'POST', 'url': URL, 'content_type': 'application/x-www-form-urlencoded', 'fields': [{'name': 'who', 'value': 'Lee'}], 'body': '',
           'body_bytes': 7, 'body_sha256': 'a' * 64, 'control': 'Send request', 'typed': [{'field': 'Name', 'value': 'Lee'}]}
HELD = {'state': 'waiting_for_owner', 'request': REQUEST, 'digest': 'd' * 64, 'picture': {'image': 'aW1n', 'sha256': 'c' * 64, 'width': 900, 'height': 1100}}


class Browser(unittest.TestCase):
    def setUp(self):
        self.results = {}
        self.sent = []
        self.replies = {'submit': HELD, 'send': {**VIEW, 'text': 'Received, number 77', 'sent': True, 'http_status': 200}}
        self.admit = self.enterContext(patch.object(pages, 'admit'))
        self.enterContext(patch.object(client, 'step', self.answer))
        self.session = self.again()

    def answer(self, session, op, **fields):
        self.sent.append((op, fields))
        value = self.replies.get(op, VIEW)
        if isinstance(value, Exception):
            raise value
        return value

    def again(self):
        """The reply starts over from what was saved, as after an approval."""
        reads = SimpleNamespace(actor='owner', identity='task', doc={'text': 'Book here ' + URL}, results=json.loads(json.dumps(self.results)), check=Mock())

        def save(key, value):
            reads.results[key] = self.results[key] = json.loads(json.dumps(value))
        reads.save = save
        return browser.Session(reads)

    def fill(self, session):
        session.open({'url': URL})
        return session.step({'action': 'type', 'element': 'e1', 'text': 'Lee'})

    def test_pause_then_one_send(self):
        self.fill(self.session)
        self.admit.side_effect = privacy_tasks.PrivacyPause({'id': 'card', 'checkpoint': 'x'})
        with self.assertRaises(privacy_tasks.PrivacyPause) as paused:
            self.session.submit({'element': 'e2'})
        payload = self.admit.call_args.args[3]
        reference = payload['messages'][0]['content'][0]
        self.assertEqual(paused.exception.card['media_previews'], [{'id': reference['id'], 'sha256': 'c' * 64, 'image': 'aW1n'}])
        self.assertEqual({k: payload[k] for k in REQUEST}, REQUEST)
        self.assertNotIn('send', [op for op, _ in self.sent])

        self.admit.side_effect = None
        session, before = self.again(), len(self.sent)
        self.fill(session)
        result = session.submit({'element': 'e2'})
        self.assertEqual(self.sent[before:], [('send', {'digest': 'd' * 64})])
        self.assertEqual(self.admit.call_args.args[3], payload)
        self.assertEqual((result['sent'], result['text']), (True, 'Received, number 77'))
        self.assertNotIn('aW1n', json.dumps(self.results))

        session = self.again()
        self.fill(session)
        self.assertEqual(session.submit({'element': 'e2'}), result)
        self.assertEqual(len(self.sent), before + 1)

    def test_unknown_outcome_is_never_sent_again(self):
        self.fill(self.session)
        self.replies['send'] = RuntimeError('PAGE_RENDERER_UNAVAILABLE')
        self.assertEqual(self.session.submit({'element': 'e2'})['status'], 'sent_unknown')
        # A process that died while sending leaves only the marker.
        self.results['browser:3'] = {'mark': self.results['browser:3']['mark'], 'stage': 'sending'}
        session = self.again()
        self.fill(session)
        self.sent.clear()
        self.assertEqual(session.submit({'element': 'e2'})['status'], 'sent_unknown')
        self.assertEqual(self.sent, [])

    def test_interrupted_steps_are_not_repeated(self):
        self.fill(self.session)
        self.results['browser:2'] = {'mark': self.results['browser:2']['mark'], 'stage': 'started'}
        session = self.again()
        self.sent.clear()
        self.assertEqual(self.fill(session)['status'], 'interrupted')
        self.assertEqual(self.sent, [])

    def test_a_refused_call_keeps_its_number(self):
        def reply(session):
            with self.assertRaisesRegex(ValueError, 'open_the_browser_first'):
                session.step({'action': 'look'})
            with self.assertRaisesRegex(ValueError, 'url_not_supplied_by_owner'):
                session.open({'url': 'https://other.example.com/'})
            return self.fill(session)
        first, count = reply(self.session), len(self.sent)
        self.assertEqual(reply(self.again()), first)
        self.assertEqual(len(self.sent), count)

    def test_owner_step_pauses_once_and_later_cards_say_signed_in(self):
        self.session.open({'url': URL})
        self.admit.side_effect = privacy_tasks.PrivacyPause({'id': 'card'})
        with self.assertRaises(privacy_tasks.PrivacyPause):
            self.session.ask_owner({'request': ' Please sign\n in '})
        self.assertEqual(self.admit.call_args.args[2:], (URL, {'operation': 'owner_browser_step', 'method': 'GET', 'url': URL, 'request': 'Please sign in', 'browser': browser.OWNER_STEP}))
        self.assertEqual([op for op, _ in self.sent], ['open'])
        self.admit.side_effect = None
        session = self.again()
        session.open({'url': URL})
        self.assertEqual(session.ask_owner({'request': ' Please sign\n in '})['status'], 'open')
        self.assertEqual([op for op, _ in self.sent], ['open', 'resume'])
        session.submit({'element': 'e2'})
        self.assertEqual(self.admit.call_args.args[3]['browser'], browser.SEND_SIGNED_IN)
        # An interrupted hand-over continues without asking again.
        self.results['browser:2'] = {k: v for k, v in self.results['browser:2'].items() if k != 'payload'} | {'stage': 'approved'}
        session, asked = self.again(), self.admit.call_count
        session.open({'url': URL})
        session.ask_owner({'request': ' Please sign\n in '})
        self.assertEqual(self.admit.call_count, asked)

    def test_refused_review_sends_nothing(self):
        self.fill(self.session)
        self.admit.side_effect = RuntimeError('LOCAL_PRIVACY_REVIEW_UNAVAILABLE')
        self.assertEqual(self.session.submit({'element': 'e2'})['status'], 'review_refused')
        self.assertNotIn('send', [op for op, _ in self.sent])
        self.assertNotIn('aW1n', json.dumps(self.results))

    def test_opening_needs_the_owners_link_and_card(self):
        with self.assertRaisesRegex(ValueError, 'url_not_supplied_by_owner'):
            self.session.open({'url': 'https://other.example.com/'})
        with self.assertRaisesRegex(ValueError, 'open_the_browser_first'):
            self.session.step({'action': 'look'})
        self.admit.side_effect = privacy_tasks.PrivacyPause({})
        with self.assertRaises(privacy_tasks.PrivacyPause):
            self.session.open({'url': URL})
        self.assertEqual((self.sent, self.results), ([], {}))
        self.assertEqual(self.admit.call_args.args[3], {'operation': 'open_browser_session', 'method': 'GET', 'url': URL, 'browser': browser.OPERATE})
        self.admit.side_effect = None
        session = self.again()
        session.open({'url': URL})
        with self.assertRaisesRegex(ValueError, 'one_browser_per_reply'):
            session.open({'url': URL})
        self.assertEqual(session.step({'action': 'close'}), {'status': 'closed'})
        with self.assertRaisesRegex(ValueError, 'open_the_browser_first'):
            session.step({'action': 'look'})

    def test_invalid_steps(self):
        self.session.open({'url': URL})
        for bad in ({'action': 'run'}, {'action': 'click'}, {'action': 'type', 'element': 'e1'}, {'action': 'look', 'element': 'e1'}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'invalid_browser_action'):
                self.session.step(bad)

    def test_page_state_fits_one_tool_result(self):
        view = {**VIEW, 'text': 'words ' * 2000 + 'Opening hours 9-17', 'elements': [{'ref': f'e{i}', 'kind': 'link', 'name': f'Link number {i} ' + '名' * 60} for i in range(180)]}
        self.assertLess(len(json.dumps(browser.compact(view), ensure_ascii=False)), 5600)
        self.assertIn('more', browser.compact(view))
        self.assertIn('Opening hours 9-17', browser.compact(view, 'opening hours')['text'])
        self.assertEqual([e['ref'] for e in browser.compact(view, 'Link number 170')['elements']], ['e170'])

    def test_release_option(self):
        for options, expected in ((None, False), (('cloud-browser',), False), (('cloud-browser', 'cloud-browser-actions', 'gmail-read', 'page-watch'), True)):
            with launch_policy.using('personal-v1', options):
                self.assertEqual(launch_policy.allowed('services', 'browser.session'), expected)
                for name in ('cloud_browser_open', 'cloud_browser_step', 'cloud_browser_submit'):
                    self.assertEqual(launch_policy.allowed('dialogue_tools', name), expected)


if __name__ == '__main__':
    unittest.main()
