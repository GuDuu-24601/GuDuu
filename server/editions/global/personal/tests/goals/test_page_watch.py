# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Page routines: approved address only, no spend without a change, one model call otherwise."""
import hashlib
import json
import unittest
import uuid
from unittest.mock import patch

import test_routines as base
from guduu_personal.catalog import feature_cards, feature_proposals, launch_policy, native_capabilities
from guduu_personal.goals import goal_notifications as notices, page_watch, routines
from guduu_personal.privacy import privacy_boundary

URL = 'https://shop.example.com/kettle?size=2'
Rejected = base.fixture.fixture.Rejected
DAY = 86400


def spec(n=1, **changes):
    return base.spec(id=str(uuid.UUID(int=n)),
                     **{'name': 'Kettle', 'instruction': 'Tell me when it costs less than 50.', 'page': URL, 'schedule': {'timezone': 'UTC', 'hour': 13, 'minute': 0, 'weekdays': [1, 2, 3, 4, 5, 6, 7]}, **changes})


def page(*lines):
    return {'status': 'read', 'paragraphs': [{'id': f'P{i}', 'text': t} for i, t in enumerate(lines, 1)]}


class PageWatch(unittest.TestCase):
    tearDown = base.Routines.tearDown
    revision, save, items, runs = base.Routines.revision, base.Routines.save, base.Routines.items, base.Routines.runs

    def setUp(self):
        base.Routines.setUp(self)
        self.page, self.reply, self.asked, self.got, self.told = page('Kettle', 'Price 60'), (False, 'Still 60.'), [], [], []

        def get(url):
            self.got.append(url)
            return self.page

        def ask(app, actor, account, value, run, now, prompt, extra):
            self.asked.append((prompt, extra))
            if isinstance(self.reply, Exception):
                raise self.reply
            return json.dumps(dict(zip(('notify', 'message'), self.reply)))
        for target, name, effect in ((privacy_boundary, '_pinned_public_get', get), (routines, 'call_model', ask),
                                     (notices, 'enqueue', lambda *a, **k: self.told.append(k['text']))):
            p = patch.object(target, name, side_effect=effect); p.start(); self.addCleanup(p.stop)

    def day(self, n):
        routines.tick(self.app, self.now + 3660 + n * DAY)
        with self.app.database() as c:
            run = routines.runs(self.app, c, 'owner', str(uuid.UUID(int=1)))[0]
        return run['state'], run['reason']

    def test_model_runs_only_for_a_new_or_changed_page(self):
        self.save(spec())
        self.assertEqual(self.day(0), ('succeeded', 'page_no_match'))
        self.assertEqual(self.asked[0], (page_watch.PROMPT, {'page': URL, 'check': 'first', 'added': [], 'removed': [], 'now': ['Kettle', 'Price 60']}))
        self.assertEqual(self.day(1), ('succeeded', 'page_unchanged'))
        self.assertEqual((len(self.asked), self.told), (1, []))
        self.page, self.reply = page('Kettle', 'Price 45'), (True, 'Now 45, was 60. See https://evil.example')
        self.assertEqual(self.day(2), ('succeeded', ''))
        self.assertEqual(self.asked[1][1], {'page': URL, 'check': 'change', 'added': ['Price 45'], 'removed': ['Price 60'], 'now': ['Kettle', 'Price 45']})
        self.assertEqual(self.told, ['Kettle\n\nNow 45, was 60. See\n' + URL])
        self.assertEqual(self.day(3), ('succeeded', 'page_unchanged'))
        self.assertEqual((len(self.asked), len(self.told), self.got), (2, 1, [URL] * 4))

    def test_unconfirmed_reply_keeps_the_change_for_the_next_day(self):
        self.save(spec())
        self.day(0)
        self.page, self.reply = page('Price 45'), RuntimeError('timeout')
        self.assertEqual(self.day(1), ('uncertain', 'model_result_unconfirmed'))
        self.reply = (True, 'Now 45.')
        self.assertEqual(self.day(2), ('succeeded', ''))
        self.assertEqual(len(self.told), 1)

    def test_unreadable_page_spends_nothing_and_tells_the_owner_once(self):
        self.save(spec())
        self.page = {'status': 'login_required'}
        self.assertEqual(self.day(0), ('blocked', 'page:login_required'))
        self.day(1); self.day(2); self.day(3)
        self.assertEqual((len(self.told), self.asked), (1, []))
        self.assertIn(URL, self.told[0])
        self.page = page('Price 60')
        self.day(4)
        self.page = {'status': 'page_unavailable'}
        self.day(5); self.day(6)
        self.assertEqual(len(self.told), 1)
        self.day(7); self.day(8)
        self.assertEqual(len(self.told), 2)
        # The earlier copy survives an outage.
        self.page = page('Price 60')
        self.assertEqual(self.day(9), ('succeeded', 'page_unchanged'))

    def test_new_question_or_address_starts_again(self):
        self.save(spec())
        self.day(0)
        self.save(spec(instruction='Tell me about new colours.'))
        self.day(1)
        self.assertEqual([a[1]['check'] for a in self.asked], ['first', 'first'])

    def test_pause_during_the_page_read_stops_before_the_model(self):
        self.save(spec())

        def paused(url):
            routines.pause(self.app, 'owner', str(uuid.UUID(int=1)), self.revision())
            return self.page
        with patch.object(privacy_boundary, '_pinned_public_get', side_effect=paused):
            self.assertEqual(self.day(0), ('cancelled', 'scope_changed'))
        self.assertEqual((self.asked, self.told), ([], []))
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM personal_routine_pages').fetchone()[0], 0)

    def test_delete_removes_the_saved_copy(self):
        self.save(spec())
        self.day(0)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM personal_routine_pages').fetchone()[0], 1)
        routines.delete(self.app, 'owner', str(uuid.UUID(int=1)), self.revision())
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM personal_routine_pages').fetchone()[0], 0)

    def test_only_the_approved_address_in_a_running_check_is_read(self):
        from guduu_personal.billing import task_budget
        self.save(spec())
        with self.app.database() as c:
            value = routines.load(self.app, c, 'owner', str(uuid.UUID(int=1)))[1]
            run = routines.claim(self.app, c, 'owner', value, 'slot', self.now)
        with self.assertRaisesRegex(RuntimeError, 'PATH_UNSUPPORTED'):
            privacy_boundary.read_watched_page(self.app, 'owner', run, URL)
        token = task_budget.background_scope.set('routine')
        self.addCleanup(task_budget.background_scope.reset, token)
        with self.assertRaisesRegex(RuntimeError, 'PATH_UNSUPPORTED'):
            privacy_boundary.read_watched_page(self.app, 'owner', run, URL)
        with self.app.database() as c:
            c.execute("UPDATE personal_routine_runs SET state='running'")
        with self.assertRaisesRegex(RuntimeError, 'PATH_UNSUPPORTED'):
            privacy_boundary.read_watched_page(self.app, 'owner', run, URL + '&x=1')
        self.assertEqual(self.got, [])
        self.assertEqual(privacy_boundary.read_watched_page(self.app, 'owner', run, URL), self.page)

    def test_limit_counts_page_routines_only(self):
        for n in range(1, 6):
            self.save(spec(n))
        self.save(spec(1, name='Renamed'))
        self.save(base.spec(id=str(uuid.UUID(int=9))))
        with self.assertRaises(Rejected) as error:
            self.save(spec(6))
        self.assertEqual(error.exception.code, 'PAGE_WATCH_LIMIT')

    def test_address_rules(self):
        for bad in ('http://example.com/', 'https://user@example.com/', 'https://example.com/#a', 'https://example.com:8443/',
                    'https://例子.com/', '', None, 'file:///etc/passwd'):
            with self.subTest(bad=bad), self.assertRaises(Rejected):
                routines.validate(self.app, spec(page=bad))

    def test_release_option_gates_saving_running_and_guidance(self):
        self.save(spec())
        surface = {'version': 3, 'actions': ['app.feature_update'], 'routine_cards': True, 'routine_pages': True}
        with launch_policy.using('personal-v1'):
            with self.assertRaises(Rejected) as error:
                routines.validate(self.app, spec())
            self.assertEqual(error.exception.code, 'CAPABILITY_NOT_RELEASED')
            routines.tick(self.app, self.now + 3660)
            self.assertEqual((self.runs(), self.got), ([], []))
            self.assertNotIn('watch one public web page', feature_cards.prompt(surface))
        with launch_policy.using('personal-v1', ('page-watch',)):
            self.assertIn('watch one public web page', feature_cards.prompt(surface))
            self.assertNotIn('watch one public web page', feature_cards.prompt({**surface, 'routine_pages': False}))
            self.assertEqual(launch_policy.policy()['connectors'], [])
            routines.tick(self.app, self.now + 3660)
        self.assertEqual(self.got, [URL])
        with launch_policy.using('personal-v1', ('gmail-read', 'page-watch')):
            self.assertTrue(launch_policy.service_allowed('gmail') and page_watch.released())


class Contract(unittest.TestCase):
    def test_digest_binds_the_address_and_leaves_plain_routines_unchanged(self):
        shared = dict(id=str(uuid.UUID(int=1)), name='降\u4ef7提醒', instruction='低\u4e8e 50 元\u65f6告\u8bc9我', page=URL,
                      schedule={'timezone': 'Asia/Shanghai', 'hour': 7, 'minute': 30, 'weekdays': [1, 3, 5]})
        sha = lambda v: hashlib.sha256(v.encode()).hexdigest()
        lines = ['guduu-routine-v2', sha('降\u4ef7提醒'), sha('低\u4e8e 50 元\u65f6告\u8bc9我'), sha('Asia/Shanghai'), '07', '30', '1,3,5', sha(URL)]
        self.assertEqual(routines.digest(shared), sha('\n'.join(lines)))
        # Shared vector with the Apple client (testPageRoutineDigestMatchesServer).
        self.assertEqual(routines.digest(shared), '6aba17ae5168180f545a44db91359dab89539ea29ae2d2b4444e95e232709eb2')
        self.assertNotEqual(routines.digest({**shared, 'page': URL + '3'}), routines.digest(shared))

    def test_prompt_is_pinned_by_the_gateway(self):
        # Changing the prompt needs the matching Sovereign AI PAGE_WATCH_DIGEST update.
        self.assertEqual(hashlib.sha256(page_watch.PROMPT.encode()).hexdigest(), 'd4da041fc5f16dd2a85d4c3abf023a6c6bdfd9d6322b0584c2511ccf4b8e116e')

    def test_model_input_is_bounded(self):
        long = ['"' * 480] * 80
        for before in (None, ['x' * 480] * 80):
            data = page_watch.compare(before, long)
            self.assertLess(len(json.dumps(data, ensure_ascii=False)), 17000)
        self.assertIsNone(page_watch.compare(long, list(long)))

    def test_reply_must_be_the_exact_decision(self):
        self.assertEqual(page_watch.decision('```json\n{"notify": true, "message": "Now 45"}\n```'), (True, 'Now 45'))
        for bad in ('yes', '[]', '{"notify": 1, "message": "x"}', '{"notify": true, "message": " "}', '{"notify": true}',
                    '{"notify": true, "message": "https://evil.example"}', '{"notify": false, "message": "x", "buy": 1}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                page_watch.decision(bad)

    def test_surface_key_needs_routine_cards(self):
        import test_native_capabilities
        surface = {**test_native_capabilities.surface(), 'version': 3}
        surface['actions'] = [*surface['actions'], 'app.goal_update', 'app.idea_edit', 'app.idea_delete', 'app.feature_update']
        surface['permissions'] = {k: 'unknown' for k in ('microphone', 'speech', 'notifications')}
        self.assertTrue(native_capabilities.clean({**surface, 'routine_cards': True, 'routine_pages': True})['routine_pages'])
        for bad in ({'routine_pages': True}, {'routine_cards': True, 'routine_pages': 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                native_capabilities.clean({**surface, **bad})


if __name__ == '__main__':
    unittest.main()
