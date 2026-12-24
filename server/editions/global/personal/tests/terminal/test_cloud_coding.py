# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-run membership regression cases; no GitHub/model/execution calls."""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
import unittest
import json
import tempfile
from pathlib import Path
from guduu_personal.terminal import cloud_coding

class Membership(unittest.TestCase):
    def entitlement(self,plan):
        @contextmanager
        def tx():yield object()
        store=SimpleNamespace(tx=tx,current=lambda c,actor:dict(plan=plan,ends=2000000000) if plan else None)
        with patch.object(cloud_coding.stripe_billing,'store',return_value=store):
            return cloud_coding.entitlement(SimpleNamespace(ROOT='unused'),'owner')
    def test_free_and_displayed_pro_are_excluded(self):
        self.assertEqual(self.entitlement(None),0)
        self.assertEqual(self.entitlement('starter'),0)
    def test_max_ultra_and_founder_are_eligible_until_period_end(self):
        for plan in ('pro','ultra','founder'):self.assertEqual(self.entitlement(plan),2000000000)
class CodingTestAccess(unittest.TestCase):
    def access(self,grants):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'grants.json';path.write_text(json.dumps(dict(version=1,scope='cloud_coding',grants=grants)))
            with patch.dict('os.environ',{'PERSONAL_CODING_TEST_GRANTS':str(path)}),patch.object(cloud_coding.time,'time',return_value=1000):
                return cloud_coding.test_access_until('owner')
    def test_scope_identity_expiry_and_revocation(self):
        grant=dict(actor='owner',starts=900,ends=1500,enabled=True)
        self.assertEqual(self.access([grant]),1500)
        for changes in [dict(actor='another'),dict(ends=999),dict(enabled=False),dict(ends=900+7*86400+1),dict(starts=1100)]:
            self.assertEqual(self.access([dict(grant,**changes)]),0)
        self.assertEqual(self.access([grant,grant]),0)
if __name__=='__main__':unittest.main()


class CommandPreviewTests(unittest.TestCase):
    def test_newest_result_and_true_truncation_without_mutating_logs(self):
        from guduu_personal.terminal.cloud_coding import model_commands
        commands=[dict(id=str(i),command='x'*4000,output=str(i)*3000,exit_code=0,state='succeeded',output_truncated=False) for i in range(4)]
        preview=model_commands(commands)
        self.assertEqual([x['id'] for x in preview],['3','2','1'])
        self.assertEqual(len(preview[0]['output']),1400)
        self.assertTrue(all(x['output_truncated'] and x['command_truncated'] for x in preview))
        self.assertEqual(preview[0]['exit_code'],0)
        self.assertEqual(len(commands[3]['command']),4000)
        self.assertFalse(commands[3]['output_truncated'])

    def test_short_output_and_worker_truncation_are_preserved(self):
        from guduu_personal.terminal.cloud_coding import model_commands
        base=dict(id='job',command='ls',output='OK',exit_code=0,state='succeeded')
        self.assertFalse(model_commands([base])[0]['output_truncated'])
        self.assertTrue(model_commands([dict(base,output_truncated=True)])[0]['output_truncated'])
