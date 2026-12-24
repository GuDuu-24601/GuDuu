# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable one-use rotation, owner isolation and reconnect compatibility; no live API."""
import copy
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from guduu_personal.connectors import github_connection as github


class API:
    class Rejected(Exception): pass
    def __init__(self, root):
        self.path=Path(root)/'accounts.sqlite'
        with self.database() as c:
            c.execute('CREATE TABLE accounts(actor PRIMARY KEY, document)')
            c.execute('CREATE TABLE turns(actor,status)')
    @contextmanager
    def database(self):
        c=sqlite3.connect(self.path,timeout=3)
        c.execute('BEGIN IMMEDIATE')
        try:yield c;c.commit()
        except BaseException:c.rollback();raise
        finally:c.close()
    def account(self,c,actor):
        row=c.execute('SELECT document FROM accounts WHERE actor=?',(actor,)).fetchone()
        return json.loads(row[0]) if row else {'revision':'account-r'}
    def save(self,c,actor,value):
        c.execute('INSERT OR REPLACE INTO accounts VALUES (?,?)',(actor,json.dumps(value)))
    def identify(self):return 'owner'
    def snapshot(self,c,actor):return {'github_connection':github.projection(self.account(c,actor))}
    def get(self,actor='owner'):
        with self.database() as c:return self.account(c,actor)
    def put(self,a,actor='owner'):
        with self.database() as c:self.save(c,actor,a)


class RenewalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.api=API(self.tmp.name)
        self.enterContext(patch.dict('os.environ',{'PERSONAL_GITHUB_CLIENT_ID':'test-client-123'}))
        self.clock=self.enterContext(patch.object(github.time,'time',return_value=1000))
        self.a={'revision':'account-r','github_connection':{'revision':'connection-r','login':'owner','user_id':7,
            'selected':'org/repo','token':'ghu_old','expires':1100,'refresh_token':'ghr_old',
            'refresh_expires':20000000,'client':'test-client-123'},'connection_grants':[{'connection':'connection-r'}]}
        self.api.put(self.a)
        self.response={'access_token':'ghu_new','expires_in':28800,'refresh_token':'ghr_new','refresh_token_expires_in':15897600}
    def test_rotate_atomically_preserves_selection_revision_and_grants(self):
        binding=github.conversation_binding(self.a)
        with patch.object(github,'call',return_value=self.response) as call:
            github.renew(self.api,'owner');github.renew(self.api,'owner')
        call.assert_called_once_with('POST','/login/oauth/access_token',data={'client_id':'test-client-123','grant_type':'refresh_token','refresh_token':'ghr_old'})
        a=self.api.get();g=a['github_connection']
        self.assertEqual((g['token'],g['refresh_token']),('ghu_new','ghr_new'))
        self.assertEqual(g['selected'],'org/repo');self.assertEqual(a['revision'],'account-r')
        self.assertEqual(github.conversation_binding(a),binding)
        self.assertEqual(a['connection_grants'],self.a['connection_grants'])
        self.assertEqual(github.projection(a)['renewal'],'automatic')
        self.assertNotIn('ghr_',json.dumps(github.projection(a)))
    def test_access_expired_but_refresh_valid_recovers(self):
        self.a['github_connection']['expires']=900;self.api.put(self.a)
        self.assertEqual(github.projection(self.a)['status'],'connected')
        with patch.object(github,'call',return_value=self.response):github.renew(self.api,'owner')
        self.assertEqual(github.token(self.api.get()),'ghu_new')
    def test_legacy_expired_refresh_and_changed_client_never_spend(self):
        for change in ({'refresh_token':''},{'refresh_expires':999},{'client':'different-app'}):
            a=copy.deepcopy(self.a);a['github_connection'].update(change);self.api.put(a)
            with patch.object(github,'call') as call:github.renew(self.api,'owner')
            call.assert_not_called();self.assertEqual(self.api.get(),a)
    def test_other_actor_cannot_refresh_owner(self):
        with patch.object(github,'call') as call:github.renew(self.api,'other')
        call.assert_not_called();self.assertEqual(self.api.get(),self.a)
    def test_concurrent_requests_only_one_exchange_and_database_not_held(self):
        started=threading.Event();finish=threading.Event();errors=[]
        def remote(*args,**kwargs):started.set();self.assertTrue(finish.wait(3));return self.response
        def worker():
            try:github.renew(self.api,'owner')
            except BaseException as e:errors.append(e)
        with patch.object(github,'call',side_effect=remote) as call:
            t=threading.Thread(target=worker);t.start();self.assertTrue(started.wait(3))
            github.renew(self.api,'owner')
            with self.assertRaises(github.Unavailable):github.token(self.api.get())
            finish.set();t.join(3)
            self.assertFalse(t.is_alive());self.assertEqual(errors,[]);self.assertEqual(call.call_count,1)
        self.assertEqual(github.token(self.api.get()),'ghu_new')
    def test_late_reply_cannot_resurrect_disconnect_or_replace_new_login(self):
        for new in ({'revision':'disconnect'}, {'revision':'new-login','token':'ghu_other','expires':9000}):
            self.api.put(self.a)
            def remote(*args,**kwargs):
                latest=self.api.get();latest['github_connection']=new;self.api.put(latest);return self.response
            with patch.object(github,'call',side_effect=remote):github.renew(self.api,'owner')
            self.assertEqual(self.api.get()['github_connection'],new)
    def test_transport_unknown_is_persisted_and_not_retried(self):
        with patch.object(github,'call',side_effect=github.Unavailable('private raw response')) as call:
            github.renew(self.api,'owner');github.renew(self.api,'owner')
        self.assertEqual(call.call_count,1)
        self.assertEqual(github.projection(self.api.get())['renewal'],'reconnect')
        with self.assertRaises(github.Unavailable):github.token(self.api.get())
        self.assertNotIn('private raw response',json.dumps(self.api.get()))
    def test_crash_claim_not_replayed_after_restart(self):
        a=copy.deepcopy(self.a);a['github_connection'].update(refresh_attempt='claim',refresh_started=900);self.api.put(a)
        with patch.object(github,'call') as call:github.renew(self.api,'owner');github.renew(self.api,'owner')
        call.assert_not_called();self.assertTrue(self.api.get()['github_connection']['refresh_failed'])
    def test_bad_or_partial_rotation_does_not_replace_either_token(self):
        for value in ([], {'error':'bad_refresh_token'},dict(self.response,refresh_token='ghr_old'),dict(self.response,refresh_token_expires_in=0),dict(self.response,expires_in=True),{'access_token':'ghu_new','expires_in':28800}):
            self.api.put(self.a)
            with patch.object(github,'call',return_value=value):github.renew(self.api,'owner')
            g=self.api.get()['github_connection'];self.assertTrue(g['refresh_failed']);self.assertEqual(g['token'],'ghu_old');self.assertEqual(g['refresh_token'],'ghr_old')
    def test_reconnect_same_identity_preserves_repository_new_identity_drops_it(self):
        for user_id,expected in ((7,'org/repo'),(8,None)):
            a=copy.deepcopy(self.a);a['github_connection']['pending']={'client':'test-client-123','expires':2000,'next':0,'interval':5,'device_code':'device','user_code':'ABCD-1234'};self.api.put(a)
            with patch.object(github,'call',side_effect=[self.response,{'login':'owner','id':user_id}]):
                github.handle(self.api,'owner',{'action':'github_check','revision':'account-r'})
            g=self.api.get()['github_connection'];self.assertEqual(g.get('selected'),expected);self.assertEqual(g['refresh_token'],'ghr_new');self.assertNotEqual(g['revision'],'connection-r')
    def test_start_requests_offline_access_and_disconnect_erases_pair(self):
        with patch.object(github,'call',return_value={'verification_uri':'https://github.com/login/device','user_code':'ABCD-1234','device_code':'device','expires_in':900,'interval':5}) as call:
            github.handle(self.api,'owner',{'action':'github_start','revision':'account-r'})
        self.assertEqual(call.call_args.kwargs['data']['scope'],'offline_access')
        github.handle(self.api,'owner',{'action':'github_disconnect','revision':self.api.get()['revision']})
        self.assertEqual(set(self.api.get()['github_connection']),{'revision'})

if __name__=='__main__':unittest.main()
