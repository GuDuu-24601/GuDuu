# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Failure diagnostics carry a bounded category and never exception text."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from guduu_personal.billing import task_budget
from guduu_personal.billing.weekly_usage import UsageError
from guduu_personal.execution import agent_loop, execution_trace, failure_reasons
from guduu_personal.privacy import privacy_tasks


def wrapped(cause):
    try:
        try:
            raise cause
        except BaseException as exc:
            raise RuntimeError('secret account text') from exc
    except RuntimeError as exc:
        return exc


class FailureReasons(unittest.TestCase):
    def test_model_categories(self):
        request = httpx.Request('POST', 'https://fixture.invalid')
        def status(code):
            return httpx.HTTPStatusError('x', request=request, response=httpx.Response(code, request=request))
        for exc, expected in (
                (httpx.ReadTimeout('x'), 'MODEL_TIMEOUT'), (TimeoutError(), 'MODEL_TIMEOUT'), (status(504), 'MODEL_TIMEOUT'),
                (httpx.ConnectError('x'), 'MODEL_CONNECTION_FAILED'), (status(429), 'MODEL_RATE_LIMITED'),
                (status(401), 'MODEL_AUTH_REJECTED'), (status(400), 'MODEL_REQUEST_REJECTED'), (status(503), 'MODEL_SERVICE_ERROR'),
                (asyncio.CancelledError(), 'MODEL_CANCELLED'), (RuntimeError('STOPPED'), 'MODEL_CANCELLED'),
                (UsageError('MODEL_FREE_EXHAUSTED'), 'MODEL_FUNDING_REFUSED'), (KeyError('x'), 'MODEL_UNCLASSIFIED')):
            with self.subTest(exc=type(exc).__name__, expected=expected):
                self.assertEqual(failure_reasons.model(exc), expected)
                self.assertEqual(failure_reasons.model(wrapped(exc)), expected)
                self.assertIn(expected, failure_reasons.MODEL)

    def test_pauses_are_not_reported_as_unknown(self):
        for kind, expected in ((task_budget.BudgetPause, 'MODEL_FUNDING_REFUSED'), (privacy_tasks.PrivacyPause, 'MODEL_PRIVACY_PAUSED')):
            self.assertEqual(failure_reasons.model(kind.__new__(kind)), expected)

    def test_tool_failures_say_which_stage_failed(self):
        def validate(arguments):
            if arguments.get('bad'):
                raise ValueError('INVALID')
            return arguments
        tool = SimpleNamespace(name='reader', validate=validate)
        results = {'ok': None, 'refused': ValueError('private detail'), 'limit': ValueError('page_read_limit_reached')}
        async def invoke(_, clean):
            if results[clean['kind']]:
                raise results[clean['kind']]
            return {}
        seen = []
        with patch.object(agent_loop.tool_protocol, 'invoke', invoke), \
                patch.object(execution_trace, 'emit', side_effect=lambda event, **kw: seen.append((event, kw.get('reason')))):
            for name, arguments in (('missing', {}), ('reader', {'bad': 1}), ('reader', {'kind': 'refused'}),
                                    ('reader', {'kind': 'limit'}), ('reader', {'kind': 'ok'})):
                asyncio.run(agent_loop._lookup(name, arguments, {'reader': tool}, None))
        self.assertEqual([row for row in seen if row[0] != 'tool_started'],
                         [('tool_failed', 'TOOL_UNKNOWN'), ('tool_failed', 'TOOL_INVALID_ARGUMENTS'), ('tool_failed', 'TOOL_REFUSED'),
                          ('tool_failed', 'TOOL_LIMIT_REACHED'), ('tool_finished', None)])

    def test_only_listed_reasons_are_stored(self):
        saved = []
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def execute(self, sql, *_): return SimpleNamespace(fetchone=lambda: None if 'deleted' in sql else {'thread': 't'})
        host = SimpleNamespace(database=Connection, seal=lambda actor, kind, doc: saved.append(doc))
        token = execution_trace.begin(host, 'one', 'turn')
        self.addCleanup(execution_trace.end, token)
        execution_trace.emit('model_failed', reason='MODEL_TIMEOUT')
        execution_trace.emit('tool_failed', reason='private detail')
        self.assertEqual([doc.get('reason') for doc in saved], ['MODEL_TIMEOUT', None])


if __name__ == '__main__':
    unittest.main()
