# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Prepared isolated regressions; no real account/model calls. Not yet executed."""
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
import httpx
from guduu_personal.goals import private_task_routing as routing


class Rejected(Exception):
    def __init__(self, code, status=409):
        self.code = code
        super().__init__(code)


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.doc = {'text': 'Prepare the approved report', 'task_link': {
            'room': '!task:example', 'event': '$original', 'state': 'linked'}}
        self.rows = [{'id': 'a'*32, 'thread': 'current', 'document': self.doc}]
        @contextmanager
        def database():
            yield SimpleNamespace(execute=lambda *args: self.rows)
        self.app = SimpleNamespace(database=database, unseal=lambda actor, identity, doc: doc,
            request=SimpleNamespace(headers={}), MATRIX='https://example.test', Rejected=Rejected,
            channel_identity=SimpleNamespace(actor_for=lambda *args: 'owner'))
        self.calls = []

    def read(self, app, http, url):
        self.calls.append(url)
        if url.endswith('/whoami'): return {'user_id': '@owner:example'}
        if url.endswith('/state'): return [{'type': 'm.room.create', 'state_key': '',
            'sender': '@owner:example', 'content': {'co.guduu.kind': 'personal'}}]
        if '/messages?' in url: return {'chunk': []}
        if url.endswith('/joined_rooms'): return {'joined_rooms': ['!task:example']}
        raise AssertionError(url)

    def choose(self):
        return routing.choose(self.app, 'owner', {'thread': 'current'}, 'Change the date only', [], 'b'*32)

    def test_confirmed_followup_reads_current_channel_without_directory_scan(self):
        proposed = dict(kind='existing', room='!task:example', text='A model summary must not be shared', followup=True)
        with patch.object(routing, 'read_json', side_effect=self.read), patch.object(routing, 'destination') as guard, patch.object(routing, 'select_route', return_value=proposed):
            result = self.choose()
        guard.assert_called_once()
        self.assertTrue(result['followup'])
        self.assertEqual(result['text'], 'Change the date only')
        self.assertFalse(any(url.endswith('/joined_rooms') for url in self.calls))

    def test_ambiguous_request_never_becomes_automatic_followup(self):
        with patch.object(routing, 'read_json', side_effect=self.read), patch.object(routing, 'destination'), patch.object(routing, 'select_route', return_value=dict(kind='clarify', followup=True)):
            self.assertFalse(self.choose()['followup'])

    def test_expanded_search_does_not_grant_automatic_dispatch(self):
        values = [dict(kind='new', followup=False), dict(kind='existing', room='!task:example', followup=True)]
        with patch.object(routing, 'read_json', side_effect=self.read), patch.object(routing, 'destination'), patch.object(routing, 'select_route', side_effect=values):
            result = self.choose()
        self.assertFalse(result['followup'])
        self.assertTrue(any(url.endswith('/joined_rooms') for url in self.calls))

    def test_permission_failure_stops_before_model_selection(self):
        with patch.object(routing, 'read_json', side_effect=self.read), patch.object(routing, 'destination', side_effect=Rejected('FORBIDDEN')), patch.object(routing, 'select_route') as select:
            with self.assertRaises(Rejected): self.choose()
            select.assert_not_called()

    def test_other_conversation_link_does_not_become_current_task(self):
        self.rows[0]['thread'] = 'another'
        with patch.object(routing, 'read_json', side_effect=self.read), patch.object(routing, 'destination'), patch.object(routing, 'select_route', return_value=dict(kind='existing', followup=True)):
            self.assertFalse(self.choose()['followup'])
        self.assertTrue(any(url.endswith('/joined_rooms') for url in self.calls))
