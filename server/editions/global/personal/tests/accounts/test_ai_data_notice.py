# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One general AI data agreement covers every provider, including Fable."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from guduu_personal.accounts import ai_data_notice as notice
from guduu_personal.billing import model_access, subscriber_models


class Rejected(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.status = status


class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.host = SimpleNamespace(ROOT=Path('.'), Rejected=Rejected, save=Mock(), ensure_thread=Mock(), snapshot=Mock(return_value={'ok': 1}))

    def change(self, account, accepted=True, **extra):
        body = dict(action='ai_data_consent', revision='r', accepted=accepted, policy_version=notice.POLICY)
        return notice.update(self.host, self.db, 'a', account, {**body, **extra})



    def test_withdrawal_switches_main_ai_off_and_agreeing_again_restores_it(self):
        account = {'enabled': True}
        self.change(account)
        before = account['model_access_revision']
        self.change(account, accepted=False)
        self.assertFalse(account['enabled'] or notice.accepted(account) or model_access.consent(account))
        self.assertNotEqual(account['model_access_revision'], before)
        self.assertIn("status='discarded'", self.db.execute.call_args.args[0])
        self.change(account)
        self.assertTrue(account['enabled'] and model_access.consent(account))

    def test_agreeing_never_turns_on_a_main_ai_the_person_switched_off(self):
        account = {'enabled': False}
        self.change(account, accepted=False); self.change(account)
        self.assertFalse(account['enabled'])



    def test_changed_policy_asks_again_and_invalid_input_changes_nothing(self):
        account = {'enabled': True}
        self.change(account)
        with patch.object(notice, 'POLICY', 'next'):
            self.assertFalse(notice.accepted(account))
        account = {'enabled': True}; self.host.save.reset_mock()
        for bad in (dict(policy_version='old'), dict(accepted='yes'), dict(extra=1)):
            with self.assertRaises(Rejected):
                self.change(account, **bad)
        self.assertEqual(account, {'enabled': True})
        self.host.save.assert_not_called()


if __name__ == '__main__':
    unittest.main()
