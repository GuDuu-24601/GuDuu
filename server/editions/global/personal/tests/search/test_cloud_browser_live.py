# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Live view: only the owner's running reply can be watched, and only their own turn operated."""
import contextlib
import json
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from guduu_personal.catalog import launch_policy
from guduu_personal.execution import chat_dispatch
from guduu_personal.search import cloud_browser_live as live, page_render_client as client

OPTIONS = ('cloud-browser', 'cloud-browser-actions', 'cloud-browser-live')
OPEN = {'browser:1': {'mark': 'm', 'session': 'a' * 32, 'payload': {}}}
CARD = {'payload': {'operation': 'owner_browser_step', 'request': 'Please sign in'}}


class Rejected(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.status = status


class Live(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(':memory:')
        self.database.row_factory = sqlite3.Row
        self.database.execute('CREATE TABLE turns(actor,thread,id,status,document)')
        self.app = SimpleNamespace(database=lambda: contextlib.nullcontext(self.database), unseal=lambda actor, key, value: json.loads(value), Rejected=Rejected)
        self.enterContext(patch.dict(os.environ, {'PERSONAL_PAGE_RENDERER_SOCKET': '/run/x.sock'}))
        self.enterContext(launch_policy.using('personal-v1', OPTIONS))
        self.step = self.enterContext(patch.object(client, 'step', return_value={'schema': 's', 'state': 'live', 'number': '4', 'control': 'assistant', 'image': 'aW1n', 'width': 900, 'height': 1100, 'other': 1}))

    def turn(self, status, results=OPEN, **doc):
        self.database.execute('DELETE FROM turns')
        self.database.execute('INSERT INTO turns VALUES(?,?,?,?,?)', ('owner', 'here', 't', status, json.dumps({'authorized_read_results': results, **doc})))

    def view(self, actor='owner', **changes):
        return live.handle(self.app, actor, {'action': 'cloud_browser_view', 'revision': 'r', 'thread': 'here', 'id': 't', 'after': '3', **changes})['cloud_browser']

    def act(self, **changes):
        return live.handle(self.app, 'owner', {'action': 'cloud_browser_input', 'revision': 'r', 'thread': 'here', 'id': 't', 'kind': 'text', 'x': '', 'y': '', 'text': 'hunter2', **changes})['cloud_browser']

    def test_owner_watches_the_running_reply(self):
        self.turn('pending')
        self.assertEqual(self.view(), {'state': 'live', 'number': '4', 'control': 'assistant', 'image': 'aW1n', 'width': 900, 'height': 1100})
        self.step.assert_called_once_with('a' * 32, 'view', after='3')
        self.step.side_effect = RuntimeError('PAGE_RENDERER_UNAVAILABLE')
        self.assertEqual(self.view(), {'state': 'no_picture'})

    def test_nothing_for_others_or_finished_work(self):
        self.turn('pending')
        for changes in ({'actor': 'other'}, {'thread': 'elsewhere'}, {'id': 'u'}):
            with self.assertRaises(Rejected):
                self.view(**changes)
        for status, results in (('succeeded', OPEN), ('stopped', OPEN), ('pending', {}), ('pending', {**OPEN, 'browser:2': {'mark': 'm', 'closed': True}})):
            self.turn(status, results)
            with self.assertRaises(Rejected):
                self.view()
            self.assertIsNone(live.project({'authorized_read_results': results}, status))
        self.step.assert_not_called()

    def test_owner_operates_only_during_their_own_step(self):
        for status, card in (('pending', None), ('privacy_paused', {'payload': {'operation': 'send_browser_request'}})):
            self.turn(status, privacy_review=card)
            with self.assertRaises(Rejected) as refused:
                self.act()
            self.assertEqual(refused.exception.status, 409)
        self.step.assert_not_called()
        self.turn('privacy_paused', privacy_review=CARD)
        self.step.return_value = {'state': 'owner_control', 'extra': 1}
        before = self.database.execute('SELECT document FROM turns').fetchone()[0]
        self.assertEqual(self.act(), {'state': 'owner_control'})
        self.step.assert_called_once_with('a' * 32, 'owner', action='text', x='', y='', text='hunter2')
        self.assertEqual(self.database.execute('SELECT document FROM turns').fetchone()[0], before)
        self.assertEqual(live.project({'authorized_read_results': OPEN, 'privacy_review': CARD}, 'privacy_paused'), {'live': True, 'owner_step': 'Please sign in'})

    def test_invalid_requests(self):
        self.turn('privacy_paused', privacy_review=CARD)
        for changes in ({'kind': 'run'}, {'x': '-1'}, {'x': 3}, {'text': 'x' * 2001}, {'session': 'b' * 32}):
            with self.assertRaises(Rejected):
                self.act(**changes)
        with self.assertRaises(Rejected):
            self.view(after='x')
        self.step.assert_not_called()

    def test_release_option(self):
        for action in ('cloud_browser_view', 'cloud_browser_input'):
            self.assertIs(chat_dispatch.feature_handler(action), live.handle)
            self.assertTrue(launch_policy.allowed('actions', action))
        with launch_policy.using('personal-v1', OPTIONS[:2]):
            self.assertFalse(launch_policy.allowed('actions', 'cloud_browser_view'))
            self.assertFalse(launch_policy.allowed('dialogue_tools', 'cloud_browser_ask_owner'))
            self.assertIsNone(live.project({'authorized_read_results': OPEN}, 'pending'))


if __name__ == '__main__':
    unittest.main()
