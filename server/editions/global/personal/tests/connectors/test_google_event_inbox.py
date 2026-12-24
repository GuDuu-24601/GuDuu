# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64
from contextlib import nullcontext
import io
import json
import sqlite3
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from guduu_personal.connectors import google_event_inbox as inbox


class Rejected(Exception):
    pass


class EventTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        inbox.install(self.c)
        self.now=int(time.time())
        self.app=SimpleNamespace(Rejected=Rejected,database=lambda:nullcontext(self.c),account=lambda c,a:{'enabled':True})
        self.grant=self.enterContext(patch('guduu_personal.connectors.google_connection.binding',return_value='g'))
        self.enterContext(patch('guduu_personal.connectors.google_connection.projection',return_value={'gmail_readable':True,'calendar_readable':True}))
        self.token='test'*10
        inbox.bind(self.c,'alice','g','calendar','id','resource',self.token,self.now+3600,0)
        self.headers={'X-Goog-Resource-State':'exists','X-Goog-Resource-ID':'resource','X-Goog-Channel-ID':'id',
                      'X-Goog-Channel-Token':self.token,'X-Goog-Message-Number':'9'}

    def send(self,headers):
        return inbox.receive(self.app,SimpleNamespace(headers=headers),'calendar')

    def test_calendar_replay_order_and_sync(self):
        self.send({**self.headers,'X-Goog-Resource-State':'sync'})
        self.assertEqual(self.c.execute('SELECT pending FROM personal_google_watches').fetchone()[0],0)
        for seq in ('9','3','9'):self.send({**self.headers,'X-Goog-Message-Number':seq})
        self.assertEqual(self.c.execute('SELECT pending,high_water FROM personal_google_watches').fetchone(),(1,9))

    def test_calendar_revoke_owner_and_resource(self):
        for field in ('X-Goog-Channel-Token','X-Goog-Resource-ID'):
            with self.assertRaises(Rejected):self.send({**self.headers,field:'other'})
        with self.assertRaises(ValueError):inbox.bind(self.c,'bob','g','calendar','id','resource',self.token,self.now+3600,0)
        self.grant.return_value='new'
        self.send(self.headers)
        self.assertEqual(self.c.execute('SELECT pending FROM personal_google_watches').fetchone()[0],0)

    def test_gmail_signed_envelope_replay_and_audience(self):
        private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        public=private.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        config=dict(pubsub_public_keys={'kid':public},pubsub_service_account='svc@test',pubsub_audience='expected')
        self.enterContext(patch('guduu_personal.connectors.google_connection.config',return_value=config))
        def encode(raw):return base64.urlsafe_b64encode(raw).decode().rstrip('=')
        def jwt(aud):
            head=encode(b'{"alg":"RS256","kid":"kid"}')
            claims=encode(json.dumps(dict(aud=aud,iss='https://accounts.google.com',email='svc@test',email_verified=True,
                                         iat=self.now,exp=self.now+3600)).encode())
            payload=head+'.'+claims
            return 'Bearer '+payload+'.'+encode(private.sign(payload.encode(),padding.PKCS1v15(),hashes.SHA256()))
        inbox.bind(self.c,'alice','g','gmail','a@test','projects/p/subscriptions/s','',self.now+3600,42)
        def send(aud,subscription):
            data=base64.b64encode(b'{"emailAddress":"a@test","historyId":"47"}').decode()
            raw=json.dumps({'subscription':subscription,'message':{'data':data}}).encode()
            return inbox.receive(self.app,SimpleNamespace(headers={'Authorization':jwt(aud)},stream=io.BytesIO(raw)),'gmail')
        with self.assertRaises(Rejected):send('other','projects/p/subscriptions/s')
        with self.assertRaises(Rejected):send('expected','projects/p/subscriptions/other')
        for _ in range(2):send('expected','projects/p/subscriptions/s')
        self.assertEqual(self.c.execute("SELECT pending,high_water FROM personal_google_watches WHERE source='gmail'").fetchone(),(1,47))

    def test_disable_during_watch_creation_cannot_restore_grant(self):
        body=dict(action='google_event_watch',revision='',source='calendar',enabled=True)
        self.app.identify=lambda:'alice'
        self.app.account=lambda c,a:{'enabled':True,'google_connection':{'email':'alice@test'}}
        self.c.execute('DELETE FROM personal_google_watches')
        def provider(url,json,headers):
            inbox.configure(self.app,'alice',{**body,'enabled':False})
            return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{
                'id':json['id'],'resourceId':'res','expiration':(self.now+3600)*1000})
        with patch('guduu_personal.connectors.google_connection.config',return_value={}), patch('guduu_personal.connectors.google_connection.access',return_value=('fixture','g')), patch('guduu_personal.privacy.privacy_http.Client') as factory:
            factory.return_value.__enter__.return_value.post.side_effect=provider
            with self.assertRaises(Rejected):inbox.configure(self.app,'alice',body)
        self.assertEqual(self.c.execute('SELECT count(*) FROM personal_google_watches').fetchone()[0],0)

    def test_unknown_watch_is_not_resent(self):
        body=dict(action='google_event_watch',revision='',source='calendar',enabled=True)
        self.app.identify=lambda:'alice'
        self.app.account=lambda c,a:{'enabled':True,'google_connection':{'email':'alice@test'}}
        self.c.execute('DELETE FROM personal_google_watches')
        with patch('guduu_personal.connectors.google_connection.config',return_value={}), patch('guduu_personal.connectors.google_connection.access',return_value=('fixture','g')), patch('guduu_personal.privacy.privacy_http.Client') as factory:
            send=factory.return_value.__enter__.return_value.post
            send.side_effect=RuntimeError('UNCONFIRMED')
            for _ in range(2):
                with self.assertRaises(Rejected):inbox.configure(self.app,'alice',body)
            self.assertEqual(send.call_count,1)

    def gmail_setup(self):
        self.app.identify=lambda:'alice'
        self.accounts={'alice':{'enabled':True,'google_connection':{'email':'Shared@test'}},
                       'bob':{'enabled':True,'google_connection':{'email':'shared@test'}}}
        self.app.account=lambda c,a:self.accounts[a]
        self.c.execute('DELETE FROM personal_google_watches')
        cfg=dict(pubsub_topic='projects/p/topics/t',pubsub_subscription='projects/p/subscriptions/s',
                 pubsub_service_account='svc@test',pubsub_audience='aud',pubsub_public_keys={'kid':'k'})
        self.enterContext(patch('guduu_personal.connectors.google_connection.config',return_value=cfg))
        self.enterContext(patch('guduu_personal.connectors.google_connection.access',return_value=('fixture','g')))
        factory=self.enterContext(patch('guduu_personal.privacy.privacy_http.Client'))
        self.post=factory.return_value.__enter__.return_value.post
        self.post.return_value=SimpleNamespace(raise_for_status=lambda:None,
            json=lambda:{'historyId':'5','expiration':(self.now+3600)*1000})
        return dict(action='google_event_watch',revision='',source='gmail',enabled=True)

    def attempts(self):
        return self.c.execute('SELECT count(*) FROM personal_google_watch_attempts').fetchone()[0]

    def test_address_bound_to_active_other_owner_is_a_clean_conflict(self):
        body=self.gmail_setup()
        inbox.bind(self.c,'bob','g','gmail','shared@test','projects/p/subscriptions/s','',self.now+3600,1)
        with self.assertRaises(Rejected) as error:inbox.configure(self.app,'alice',body)
        self.assertEqual(error.exception.args,('WATCH_ALREADY_BOUND',409))
        self.assertEqual(self.attempts(),0)
        self.assertEqual(self.c.execute('SELECT actor FROM personal_google_watches').fetchall(),[('bob',)])

    def test_after_other_owner_disconnects_same_address_can_bind(self):
        body=self.gmail_setup()
        inbox.bind(self.c,'bob','g','gmail','shared@test','projects/p/subscriptions/s','',self.now+3600,1)
        inbox.forget(self.c,'bob')
        self.assertEqual(inbox.configure(self.app,'alice',body)['enabled'],True)
        self.assertEqual(self.c.execute('SELECT actor FROM personal_google_watches').fetchall(),[('alice',)])
        self.assertEqual(self.attempts(),0)

    def test_stale_watch_of_revoked_other_owner_is_released(self):
        body=self.gmail_setup()
        inbox.bind(self.c,'bob','old-grant','gmail','shared@test','projects/p/subscriptions/s','',self.now+3600,1)
        self.assertEqual(inbox.configure(self.app,'alice',body)['enabled'],True)
        self.assertEqual(self.c.execute('SELECT actor FROM personal_google_watches').fetchall(),[('alice',)])

    def test_rejected_watch_request_can_be_tried_again(self):
        from guduu_personal.privacy import privacy_http
        body=self.gmail_setup()
        request=privacy_http.Request('POST','https://gmail.googleapis.com/gmail/v1/users/me/watch')
        response=privacy_http.Response(403,request=request)
        def refuse():raise privacy_http.HTTPStatusError('denied',request=request,response=response)
        self.post.return_value=SimpleNamespace(raise_for_status=refuse,json=lambda:{})
        with self.assertRaises(Rejected) as error:inbox.configure(self.app,'alice',body)
        self.assertEqual(error.exception.args,('WATCH_NOT_CONFIRMED',409))
        self.assertEqual(self.attempts(),0)
        self.post.return_value=SimpleNamespace(raise_for_status=lambda:None,
            json=lambda:{'historyId':'5','expiration':(self.now+3600)*1000})
        self.assertEqual(inbox.configure(self.app,'alice',body)['enabled'],True)
        self.assertEqual(self.post.call_count,2)
