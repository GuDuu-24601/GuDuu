# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import os
import signal
import unittest

from guduu_personal.channel.listener_shutdown import serve


class ShutdownTests(unittest.TestCase):
    def test_finish_current_batch_without_polling_next_owner(self):
        events = []
        previous = signal.getsignal(signal.SIGTERM)

        def poll(owner):
            events.append(owner)
            os.kill(os.getpid(), signal.SIGTERM)
            os.kill(os.getpid(), signal.SIGTERM)
            events.append('cursor committed')

        serve(lambda: None, lambda: [{'owner': 1}, {'owner': 2}], poll)
        self.assertEqual(events, [1, 'cursor committed'])
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)

    def test_during_initialization(self):
        serve(lambda: os.kill(os.getpid(), signal.SIGINT), self.fail, self.fail)

    def test_incomplete_batch_is_not_a_clean_drain(self):
        def poll(owner):
            os.kill(os.getpid(), signal.SIGTERM)
            raise RuntimeError('fixture')

        with self.assertRaisesRegex(SystemExit, 'drain confirmation'):
            serve(lambda: None, lambda: [{'owner': 1}], poll)
