# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-delegated checks for delivery boundaries. No live GitHub operations."""
import copy
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from guduu_personal.terminal import draft_pr


class Rejected(Exception):
    pass


class API:
    Rejected=Rejected
    def __init__(self, root):
        self.ROOT=Path(root)
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row
        self.c.execute('CREATE TABLE turns (actor,id,thread,status,document)')
        self.a={'revision':'r','thread':'thread','github_connection':{'revision':'connection'}}
        self.doc={'code_proposal':{'version':2,'repository':'owner/repo','commit':'a'*40,'files':[{'path':'file.py','content':'x=2\n','before_sha256':'before','after_sha256':'after'}]}}
        self.c.execute('INSERT INTO turns VALUES (?,?,?,?,?)',('actor','turn','thread','succeeded',json.dumps(self.doc)))
    @contextmanager
    def database(self):
        yield self.c
        self.c.commit()
    def account(self,c,actor):return copy.deepcopy(self.a)
    def identify(self):return 'actor'
    def unseal(self,actor,kind,value):return json.loads(value)
    def seal(self,actor,kind,value):return json.dumps(value)
    def snapshot(self,c,actor):return {'turn':json.loads(c.execute('SELECT document FROM turns WHERE actor=?',(actor,)).fetchone()[0])}


class DraftDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.api=API(self.tmp.name)
        self.target={'repository_id':12,'base':'main','tree':'b'*40,'entries':[{'path':'file.py','mode':'100644','type':'blob','content':'x=2\n'}]}
        self.stack=[]
        for p in [patch.object(draft_pr,'baseline',return_value=('token','/repos/owner/repo',self.target)),
                  patch.object(draft_pr,'write_permissions'),patch.object(draft_pr.github,'call',return_value=[]),
                  patch.dict(os.environ,{'PERSONAL_GITHUB_DRAFT_PR':'1'})]:
            self.stack.append(p.start());self.addCleanup(p.stop)
    def action(self,name,**fields):
        return draft_pr.handle(self.api,'actor',{'action':name,'revision':'r','turn':'turn',**fields})
    def prepare(self):return self.action('proposal_prepare')['turn']['draft_pr']['id']
    def test_prepare_and_cancel_never_write(self):
        with patch.object(draft_pr,'write') as write:
            key=self.prepare(); result=self.action('proposal_cancel',confirmation=key)
            self.assertEqual(result['turn']['draft_pr']['state'],'cancelled');write.assert_not_called()
    def test_disabled_gate_never_writes(self):
        key=self.prepare()
        with patch.dict(os.environ,{'PERSONAL_GITHUB_DRAFT_PR':'0'}),patch.object(draft_pr,'write') as write:
            result=self.action('proposal_confirm',confirmation=key)
            self.assertIn('尚未啟用',result['proposal_notice']);write.assert_not_called()
    def test_stale_source_stops_before_write(self):
        key=self.prepare()
        with patch.object(draft_pr,'baseline',side_effect=draft_pr.github.Unavailable('changed')),patch.object(draft_pr,'write') as write:
            self.action('proposal_confirm',confirmation=key);write.assert_not_called()
    def test_unknown_write_cannot_be_replayed(self):
        key=self.prepare()
        def remote(access,base,endpoint,payload):
            if endpoint=='/git/refs':raise draft_pr.github.Unavailable('unknown')
            return {'sha':'c'*40}
        with patch.object(draft_pr,'write',side_effect=remote) as write:
            first=self.action('proposal_confirm',confirmation=key)
            self.assertEqual(first['turn']['draft_pr']['state'],'uncertain')
            self.action('proposal_confirm',confirmation=key)
            self.assertEqual(write.call_count,3)
        result=self.action('proposal_prepare')
        self.assertEqual(result['turn']['draft_pr']['state'],'uncertain')
    def test_unreferenced_tree_failure_is_failed_and_can_be_prepared_again(self):
        for failing in ('/git/trees','/git/commits'):
            key=self.prepare()
            def remote(access,base,endpoint,payload):
                if endpoint==failing:raise draft_pr.github.Unavailable('rejected')
                return {'sha':'c'*40}
            with patch.object(draft_pr,'write',side_effect=remote) as write:
                first=self.action('proposal_confirm',confirmation=key)
                self.assertEqual(first['turn']['draft_pr']['state'],'failed')
                self.assertIn('尚未建立分支',first['proposal_notice'])
                calls=write.call_count
                self.action('proposal_confirm',confirmation=key)
                self.assertEqual(write.call_count,calls)
                self.assertFalse(any(c.args[2] in ('/git/refs','/pulls') for c in write.call_args_list))
            self.assertNotEqual(self.prepare(),key)
    def test_exact_new_ref_and_draft_only(self):
        key=self.prepare()
        def remote(access,base,endpoint,payload):
            persisted=self.api.snapshot(self.api.c,'actor')['turn']['draft_pr']
            self.assertEqual(persisted['state'],'uncertain')
            if endpoint=='/git/trees':
                self.assertEqual(payload,{'base_tree':'b'*40,'tree':self.target['entries']});return {'sha':'c'*40}
            if endpoint=='/git/commits':
                self.assertEqual(payload['parents'],['a'*40]);return {'sha':'d'*40}
            if endpoint=='/git/refs':
                self.assertTrue(payload['ref'].startswith('refs/heads/guduu/preview-'));return {'object':{'sha':'d'*40}}
            self.assertEqual(endpoint,'/pulls');self.assertIs(payload['draft'],True)
            return {'number':42,'draft':True,'head':{'sha':'d'*40}}
        with patch.object(draft_pr,'write',side_effect=remote) as write:
            result=self.action('proposal_confirm',confirmation=key)
            self.assertEqual(result['turn']['draft_pr']['state'],'completed')
            self.action('proposal_confirm',confirmation=key);self.assertEqual(write.call_count,4)
    def test_other_actor_cannot_use_turn(self):
        with self.assertRaises(Rejected):
            draft_pr.handle(self.api,'other',{'action':'proposal_prepare','revision':'r','turn':'turn'})
    def test_connection_changed_blocks_confirmation(self):
        key=self.prepare();self.api.a['github_connection']['revision']='new'
        with patch.object(draft_pr,'write') as write:
            self.action('proposal_confirm',confirmation=key);write.assert_not_called()


if __name__=='__main__':unittest.main()
