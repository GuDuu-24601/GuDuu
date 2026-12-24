# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Step timing in the owner trace, one catalog read per request, late sign-in recheck."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import flask
import test_sessions as fixture
from guduu_personal.chat import completion
from guduu_personal.execution import execution_trace as trace

service = fixture.service


class StepTiming(unittest.TestCase):
    call = fixture.Sessions.call
    state = fixture.Sessions.state

    def setUp(self):
        fixture.Sessions.setUp(self)
        with service.database() as c:
            trace.install(c); c.execute('DELETE FROM personal_execution_trace')

    def test_a_send_records_named_step_durations_without_content(self):
        state = self.state()
        async def generate(*args, **kwargs):
            return 'PRIVATE_REPLY', {}
        with patch.object(service, 'generate', generate):
            response = self.call(dict(action='send', revision=state['revision'], thread=state['thread'],
                                      id='b' * 32, text='PRIVATE_REQUEST', consent=True))
        self.assertEqual(response.status_code, 200, response.get_json())
        events = self.call({'action': 'execution_trace', 'turn': 'b' * 32}).get_json()['events']
        steps = [e for e in events if e['event'] == 'phase_timed']
        self.assertTrue({'tools_offered', 'goal_context', 'judgment_preview'} <= {e['phase'] for e in steps})
        for step in steps:
            self.assertEqual(set(step) - {'at'}, {'version', 'event', 'phase', 'duration_ms'})
        self.assertNotIn('PRIVATE', str(events))

    def held(self, body):
        token = trace.begin('host', 'owner', 'turn')
        try:
            body()
            return trace._pending.get()[2]
        finally:
            trace.end(token)

    def test_timings_of_an_earlier_request_are_not_carried_over(self):
        token = trace.begin('host', 'owner', 'turn')
        with trace.timed('judgment'):
            pass
        trace.end(token)
        self.assertEqual(self.held(lambda: None), [])

    def test_steps_are_held_until_the_next_event_and_never_write_inside_a_step(self):
        with patch.object(service, 'database', side_effect=AssertionError('no write during a step')):
            def step():
                with trace.timed('judgment'):
                    pass
            records = self.held(step)
        self.assertEqual([r[0]['phase'] for r in records], ['judgment'])

    def test_a_failing_step_is_still_timed(self):
        def step():
            with self.assertRaises(KeyError):
                with trace.timed('model_route'):
                    raise KeyError()
        self.assertEqual(self.held(step)[0][0]['phase'], 'model_route')

    def test_steps_before_the_turn_join_it_and_follow_the_request_start(self):
        with flask.Flask(__name__).test_request_context('/'):
            with trace.timed('admission'):
                pass
            token = trace.begin('host', 'owner', 'turn')
            try:
                held = trace._pending.get()
                self.assertEqual([r[0]['phase'] for r in held[2]], ['admission'])
                self.assertLess(held[2][0][1], held[1] + 1, 'recorded before the turn')
            finally:
                trace.end(token)

    def test_timings_per_turn_are_capped(self):
        def many():
            for _ in range(trace.TURN_LIMIT + 10):
                with trace.timed('route_free'):
                    pass
        self.assertEqual(len(self.held(many)), trace.TURN_LIMIT)


    def test_unknown_step_names_are_refused(self):
        with self.assertRaises(ValueError):
            with trace.timed('free_text'):
                pass


class CatalogOncePerRequest(unittest.TestCase):
    def test_the_platform_catalog_is_read_once_per_request_and_copied(self):
        reads = []
        def fetch(settings, path, body=None):
            reads.append(path)
            return {'models': [{'id': 'm'}]}
        settings = {'endpoint': 'https://platform.invalid', 'key': 'k'}
        with patch.object(service, '_platform_request', fetch), flask.Flask(__name__).test_request_context('/'):
            first = service.platform_request(settings, '/models')
            first['models'].clear()
            second = service.platform_request(settings, '/models')
            service.platform_request(settings, '/resolve', {'mode': 'auto'})
            service.platform_request(settings, '/resolve', {'mode': 'auto'})
        self.assertEqual(second, {'models': [{'id': 'm'}]})
        self.assertEqual(reads, ['/models', '/resolve', '/resolve'], 'Routes are always resolved fresh')
        with patch.object(service, '_platform_request', fetch), flask.Flask(__name__).test_request_context('/'):
            service.platform_request(settings, '/models')
            service.platform_request({**settings, 'key': 'other'}, '/models')
        self.assertEqual(reads.count('/models'), 2, 'Per-selection credentials share the catalog of one sign-in')
        with patch.object(service, '_platform_request', fetch), flask.Flask(__name__).test_request_context(
                '/', headers={'Authorization': 'Bearer other'}):
            service.platform_request(settings, '/models')
        self.assertEqual(reads.count('/models'), 3, 'Another sign-in never shares a catalog')
        with patch.object(service, '_platform_request', fetch), flask.Flask(__name__).test_request_context('/'):
            service.platform_request(settings, '/models')
        self.assertEqual(reads.count('/models'), 4, 'A new request reads the catalog again')


class LateSignInRecheck(unittest.TestCase):
    def finish(self, current_actor):
        class Rejected(Exception):
            def __init__(self, code, status=400):
                self.code, self.status = code, status
        host = SimpleNamespace(
            Rejected=Rejected,
            execution_replay=SimpleNamespace(resume=lambda *a: None, finish=lambda s: None, end=lambda t: None),
            execution_trace=SimpleNamespace(begin=lambda *a: None, emit=lambda *a, **k: None, end=lambda t: None),
            jsonify=lambda v: v)
        try:
            return completion.finish(host, 'owner', 't', 'succeeded', {'turns': []}, False, current_actor,
                                     {}, False, 'thread', {'revision': 'r'})
        except Rejected as exc:
            return exc.code, exc.status

    def test_an_unconfirmed_sign_in_asks_the_client_to_read_back_instead_of_signing_in(self):
        self.assertEqual(self.finish(None), ('RESULT_READ_REQUIRED', 503))

    def test_a_different_account_is_still_refused(self):
        self.assertEqual(self.finish('someone-else'), ('LOGIN_REQUIRED', 401))

    def test_the_same_account_receives_its_result(self):
        self.assertEqual(self.finish('owner'), {'turns': []})


if __name__ == '__main__':
    unittest.main()
