# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline envelope reproduction, privacy, policy drift and resource bounds."""
import copy
import json
import random
import unittest
from unittest.mock import patch
from guduu_personal.context import context_budget as budget
import context_replay as replay


class ContextReplay(unittest.TestCase):
    def assert_equivalent(self, rows, terminal=False):
        shape = replay.capture(rows, terminal=terminal)
        reconstructed = replay.reconstruct(shape)
        self.assertEqual(budget.report(rows), budget.report(reconstructed))
        try:
            budget.check(rows, decision_format='fixture' if terminal else None)
            expected = 'accepted'
        except budget.ContextLimit as exc:
            expected = exc.code
        result = replay.replay(shape)
        self.assertEqual(result['outcome'], expected)
        self.assertTrue(result['policy_matches'])
        self.assertFalse(result['original_content_reconstructed'])
        return shape

    def test_all_admission_boundaries_and_multimodal_text(self):
        cases = [
            [{'role':'system','content':'s'*64001}],
            [{'role':'user','content':'a'*32001}],
            [{'role':'user','content':'a'}]*23,
            [{'role':'system','content':'s'*64000}]+[{'role':'user','content':'a'*30000}]*2,
            [{'role':'system','content':'中'*64000},{'role':'user','content':'文'*20000}],
            [{'role':'user','content':[{'type':'text','text':'secret😀\n'}, {'type':'image_url','image_url':{'url':'PRIVATE_IMAGE'}}]}],
            [{'role':'user','content':'a'*50000}],
            [{'role':'user','content':'中'*22000}],
        ]
        for rows in cases:
            for terminal in (False, True):
                with self.subTest(rows=len(rows),terminal=terminal):
                    self.assert_equivalent(rows,terminal)

    def test_json_escape_and_utf8_counts_match_for_random_text(self):
        rng=random.Random(42)
        alphabet='Secret \"\\\b\f\n\r\t\x00\x01\x1fé中😀'
        for _ in range(50):
            self.assert_equivalent([{'role':'user','content':''.join(rng.choices(alphabet,k=1000))}])

    def test_capture_has_no_content_urls_credentials_or_extra_fields(self):
        shape=self.assert_equivalent([{'role':'user','content':'PRIVATE_SECRET','authorization':'PRIVATE_TOKEN'}])
        self.assertNotIn('PRIVATE',json.dumps(shape))
        self.assertIsNone(replay.capture([{'role':'PRIVATE','content':'secret'}]))
        self.assertIsNone(replay.capture([{'role':'user','content':'a'*(replay.MAX_CHARS+1)}]))

    def test_untrusted_shape_cannot_allocate_unbounded_data_or_dispatch(self):
        value=replay.capture([{'role':'user','content':'safe'}])
        malformed=[]
        for counts in ([10**12,0,0,0,0,0],[-1,0,0,0,0,0],[True,0,0,0,0,0]):
            v=copy.deepcopy(value);v['rows'][0]['counts']=counts;malformed.append(v)
        v=copy.deepcopy(value);v['rows']*=257;malformed.append(v)
        v=copy.deepcopy(value);v['endpoint']='https://example.invalid';malformed.append(v)
        with patch('socket.socket',side_effect=AssertionError('NETWORK_FORBIDDEN')):
            for v in malformed:
                with self.assertRaises(ValueError):replay.replay(v)
            self.assertEqual(replay.replay(value)['provider_calls'],0)

    def test_policy_changes_are_reported(self):
        shape=replay.capture([{'role':'user','content':'safe'}])
        with patch.object(budget,'MESSAGE',10):
            self.assertFalse(replay.replay(shape)['policy_matches'])

    def test_mandatory_assembly_failure_is_observed_before_sdk(self):
        with patch('guduu_personal.execution.execution_trace.emit') as emit:
            with self.assertRaises(budget.ContextLimit):budget.assemble('s'*64001,[],'now')
        event=emit.call_args
        self.assertEqual(event.args[0],'context_rejected')
        self.assertEqual(replay.replay(event.kwargs['replay_shape'])['outcome'],'CONTEXT_MESSAGE_LIMIT')
        self.assertEqual(event.kwargs['replay_shape']['stage'],'assembly')

    def test_history_eviction_trials_do_not_report_request_failure(self):
        pairs=[[{'role':'user','content':'u'*20000},{'role':'assistant','content':'a'*20000}]]*5
        with patch('guduu_personal.execution.execution_trace.emit') as emit:
            budget.assemble('system',pairs,'now')
        emit.assert_not_called()
