# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline authorization regression cases; execution awaits validation delegation."""
import copy
import json
import sqlite3
import time
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from guduu_personal.connectors import connection_access as access


class Rejected(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


class Connections(unittest.TestCase):
    def setUp(self):
        self.account = {'revision': 'rev', 'enabled': True, 'github_connection': {
            'token': 'never-expose-this-secret', 'expires': time.time()+3600,
            'revision': 'github-1', 'login': 'owner', 'selected': 'org/private'}}
        self.context = {'task': {'task_id': 'task'}, 'scope': 'membership-1', 'members': {'owner','member'}}
        self.grant = {'id': 'a'*32, 'task': 'task', 'room': 'room', 'scope': 'membership-1',
                      'name': 'Task', 'repository': 'org/private', 'state': 'active',
                      'members': ['owner','member'], 'created': time.time(),
                      'connection': access.github.conversation_binding(self.account)}
        self.account['connection_grants'] = [self.grant]

    def test_no_secret_or_device_code_in_projection(self):
        self.account['github_connection']['pending']={'device_code':'never-device-code','user_code':'ABCD-EFGH','expires':time.time()+60}
        text=json.dumps(access.projection(self.account))
        for value in ('never-expose-this-secret','never-device-code','ABCD-EFGH'):
            self.assertNotIn(value,text)

    def test_pending_wrong_room_task_and_audience_never_grant_access(self):
        self.assertEqual(access.channel_scope(self.account,self.context,'room')['repositories'],['org/private'])
        for context,room in ((None,'room'),(self.context,'other'),
                ({**self.context,'task':{'task_id':'other'}},'room'),
                ({**self.context,'scope':'membership-2'},'room')):
            self.assertEqual(access.channel_scope(self.account,context,room)['repositories'],[])
        self.grant['state']='pending'
        self.assertEqual(access.channel_scope(self.account,self.context,'room')['repositories'],[])

    def test_expiration_and_reconnect_invalidate_scope(self):
        before=access.channel_scope(self.account,self.context,'room')
        self.account['github_connection']['expires']=0
        expired=access.channel_scope(self.account,self.context,'room')
        self.assertEqual(expired['repositories'],[])
        self.assertNotEqual(before['epoch'],expired['epoch'])
        self.account['github_connection'].update(expires=time.time()+3600,revision='github-2')
        self.assertEqual(access.channel_scope(self.account,self.context,'room')['repositories'],[])

    def test_revoke_changes_epoch_even_after_empty_and_restore(self):
        old=access.channel_scope(self.account,self.context,'room')
        self.account['connection_grants']=[]
        self.account['connection_grants_revision']='revoke-1'
        self.assertNotEqual(old['epoch'],access.channel_scope(self.account,self.context,'room')['epoch'])

    def test_local_file_request_does_not_read_selected_remote_repo(self):
        with patch.object(access.github,'read') as read:
            self.assertIsNone(access.read_material(self.account,'讀取當前項目 README.md'))
            read.assert_not_called()

    def test_channel_cannot_read_ungranted_repository(self):
        with patch.object(access.github,'read') as read:
            result=access.read_material(self.account,'read https://github.com/org/other',allowed=['org/private'])
            self.assertEqual(result['status'],'not_authorized')
            read.assert_not_called()

    def test_bounded_read_reuses_account_and_rechecks_repository(self):
        with patch.object(access.github,'read',return_value={'files':[{'content':'a'*20000}]}) as read, patch.object(access.github,'authorize') as authorize:
            result=access.read_material(self.account,'read https://github.com/org/private',allowed=['org/private'])
            self.assertIs(read.call_args.args[0],self.account)
            self.assertLessEqual(len(json.dumps(result['data'],ensure_ascii=False)),8000)
            access.recheck_material(self.account,result)
            authorize.assert_called_once_with(self.account,'org/private')

    def test_remote_failure_is_not_empty_inventory(self):
        with patch.object(access.github,'read',side_effect=access.github.Unavailable('private diagnostic')):
            result=access.read_material(self.account,'read https://github.com/org/private')
            self.assertEqual(result,{'status':'unavailable','repository':'org/private'})


class GrantActions(Connections):
    def setUp(self):
        super().setUp()
        self.c=sqlite3.connect(':memory:');self.c.row_factory=sqlite3.Row
        self.c.execute('CREATE TABLE personal_task_records (actor TEXT,id TEXT,created REAL,document TEXT)')
        self.c.execute('INSERT INTO personal_task_records VALUES (?,?,?,?)',('owner','task',0,json.dumps({'channel':{'state':'created','room_id':'room','name':'Task'}})))
        self.accounts={'owner':copy.deepcopy(self.account),'other':{'revision':'other','github_connection':{}}}
        @contextmanager
        def database():
            with self.c:yield self.c
        self.app=SimpleNamespace(database=database,account=lambda c,a:copy.deepcopy(self.accounts[a]),
            save=lambda c,a,d:self.accounts.__setitem__(a,copy.deepcopy(d)),
            snapshot=lambda c,a:{'revision':self.accounts[a]['revision']},
            unseal=lambda a,k,d:json.loads(d),identify=lambda:'owner',Rejected=Rejected)
        self.migration=patch.object(access.cooperation_channel,'migrate_records');self.migration.start()
        self.live=patch.object(access.task_sharing,'live_context',return_value=self.context);self.live.start()
        self.authorization=patch.object(access.github,'authorize');self.authorization.start()

    def tearDown(self):
        self.authorization.stop();self.live.stop();self.migration.stop();self.c.close()

    def call(self,action,**fields):
        return access.handle(self.app,'owner',{'action':'connections_'+action,'revision':self.accounts['owner']['revision'],**fields})

    def test_preview_confirm_revoke_and_actor_isolation(self):
        result=self.call('prepare',task='task',repository='org/private')
        preview=result['connections']['grants'][-1]
        self.assertEqual(preview['state'],'pending')
        self.assertEqual(preview['members'],['member','owner'])
        with self.assertRaises(Rejected):
            access.handle(self.app,'other',{'action':'connections_confirm','revision':'other','id':preview['id']})
        result=self.call('confirm',id=preview['id'])
        self.assertEqual(result['connections']['grants'][-1]['state'],'active')
        result=self.call('revoke',id=preview['id'])
        self.assertFalse(any(d['id']==preview['id'] for d in result['connections']['grants']))

    def test_changed_membership_cannot_confirm_preview(self):
        result=self.call('prepare',task='task',repository='org/private')
        self.context['scope']='membership-2'
        with self.assertRaises(Rejected):self.call('confirm',id=result['connections']['grants'][-1]['id'])

    def test_stale_revision_cannot_restore_revoke(self):
        revision=self.accounts['owner']['revision']
        self.call('revoke',id='a'*32)
        with self.assertRaises(Rejected):
            access.handle(self.app,'owner',{'action':'connections_prepare','revision':revision,'task':'task','repository':'org/private'})


if __name__ == '__main__':unittest.main()
