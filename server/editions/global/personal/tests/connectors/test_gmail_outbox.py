# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import json
import time
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.connectors import gmail_outbox as mail
from guduu_personal.connectors import google_connection as google
from test_google_connection import CFG


class Outbox(unittest.TestCase):
    def setUp(self):
        fixture.Sessions.setUp(self)
        self.service=fixture.service
        config=patch.object(google,'config',return_value=CFG);config.start();self.addCleanup(config.stop)
        self.payload={'to':'recipient@example.com','subject':'Review','body':'Please review this test.'}
        _,self.draft=mail.extract('<guduu_email_draft>'+json.dumps(self.payload)+'</guduu_email_draft>',True)
        self.identity='f'*32
        with self.service.database() as c:
            account=self.service.account(c,'one')
            account['google_connection']={'client':CFG['client_id'],'generation':'g','subject':'owner','email':'owner@example.com','access_token':'fixture-access','refresh_token':'fixture-refresh','expires':time.time()+3600,'scopes':[google.GMAIL_SCOPE,google.GMAIL_SEND_SCOPE]}
            self.service.save(c,'one',account)
            self.thread=account['thread']
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?)',('one',self.identity,self.thread,'succeeded',time.time(),self.service.seal('one',self.identity,{'text':'Draft email','reply':'Review the draft','model':'fixture','email_draft':self.draft})))
        self.body={'action':'gmail_send','revision':account['revision'],'thread':self.thread,'id':self.identity,'draft_revision':self.draft['revision'],'connection_binding':mail.connection(account)['binding'],'consent':True}

    def call(self,body=None,actor='one'):
        return fixture.Sessions.call(self,body or self.body,actor=actor)

    def test_explicit_send_is_single_dispatch_and_preserves_receipt(self):
        with patch.object(mail,'dispatch',return_value='abc123') as send:
            result=self.call();again=self.call()
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['email_draft']['state'],'sent')
        self.assertEqual(again.json['email_draft']['provider_id'],'abc123')
        self.assertEqual(send.call_count,1)
        self.assertNotIn('access_token',json.dumps(result.json))

    def test_timeout_and_repeated_confirmation_never_resend(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()) as send:
            first=self.call();second=self.call()
        self.assertEqual(first.json['email_draft']['state'],'uncertain')
        self.assertEqual(second.json['email_draft']['state'],'uncertain')
        self.assertEqual(send.call_count,1)

    def test_missing_consent_foreign_owner_changed_draft_and_revoked_scope_do_not_send(self):
        with patch.object(mail,'dispatch') as send:
            self.assertEqual(self.call({**self.body,'consent':False}).status_code,400)
            self.assertEqual(self.call(actor='two').status_code,404)
            self.assertEqual(self.call({**self.body,'draft_revision':'wrong'}).status_code,409)
            with self.service.database() as c:
                a=self.service.account(c,'one');a['google_connection']['scopes']=[google.GMAIL_SCOPE];self.service.save(c,'one',a)
            self.assertEqual(self.call().status_code,409)
            send.assert_not_called()

    def test_unknown_recovery_is_read_only_and_missing_receipt_does_not_reset_draft(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):self.call()
        body={k:v for k,v in self.body.items() if k!='consent'};body['action']='gmail_check'
        with patch.object(mail,'dispatch') as send,patch.object(google,'call',return_value={'messages':[]}) as read:
            result=self.call(body)
            self.assertEqual(result.json['email_draft']['state'],'uncertain')
            send.assert_not_called();self.assertEqual(read.call_args.args[0],'GET')

    def test_sent_message_readback_resolves_unknown_without_resend(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):draft=self.call().json['email_draft']
        body={k:v for k,v in self.body.items() if k!='consent'};body['action']='gmail_check'
        message={'labelIds':['SENT'],'payload':{'headers':[{'name':'Message-ID','value':draft['message_id']},{'name':'From','value':draft['sender']},{'name':'To','value':draft['to']},{'name':'Subject','value':draft['subject']}]}}
        with patch.object(mail,'dispatch') as send,patch.object(google,'call',side_effect=[{'messages':[{'id':'abc123'}]},message]):
            result=self.call(body);send.assert_not_called()
        self.assertEqual(result.json['email_draft']['state'],'sent')
        self.assertEqual(result.json['email_draft']['verification'],'sent_mail_readback')

    def test_readback_provider_failure_keeps_unknown_and_can_recover_without_resend(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):
            draft=self.call().json['email_draft']
        body={k:v for k,v in self.body.items() if k!='consent'};body['action']='gmail_check'
        invalid=[None, {'messages':None}, {'messages':[None]},
                 {'messages':[{'id':'abc123'}]}]
        with patch.object(mail,'dispatch') as send:
            for value in invalid:
                with patch.object(google,'call',return_value=value):
                    result=self.call(body)
                    self.assertEqual(result.status_code,200)
                    self.assertEqual(result.json['email_draft']['state'],'uncertain')
            with patch.object(google,'call',side_effect=TimeoutError()):
                self.assertEqual(self.call(body).json['email_draft']['state'],'uncertain')
            headers={'Message-ID':draft['message_id'],'From':draft['sender'],'To':draft['to'],'Subject':draft['subject']}
            message={'labelIds':['SENT'],'payload':{'headers':[{'name':k,'value':v} for k,v in headers.items()]}}
            with patch.object(google,'call',side_effect=[{'messages':[{'id':'abc123'}]},message]):
                self.assertEqual(self.call(body).json['email_draft']['state'],'sent')
            send.assert_not_called()

    def test_permission_change_during_readback_does_not_disclose_result(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):self.call()
        body={k:v for k,v in self.body.items() if k!='consent'};body['action']='gmail_check'
        def revoke(*args,**kwargs):
            with self.service.database() as c:
                account=self.service.account(c,'one');account['google_connection']['generation']='changed'
                self.service.save(c,'one',account)
            return {'messages':[]}
        with patch.object(google,'call',side_effect=revoke),patch.object(mail,'dispatch') as send:
            self.assertEqual(self.call(body).status_code,409)
            send.assert_not_called()

    def test_legacy_unknown_send_does_not_infer_sender_identity_after_reauthorization(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):self.call()
        with self.service.database() as c:
            doc,draft=mail.load(self.service,c,'one',self.body)
            draft.pop('sender_key',None);mail.save(self.service,c,'one',self.body,doc)
            account=self.service.account(c,'one')
            account['google_connection']['generation']='new-grant'
            self.service.save(c,'one',account)
        body={k:v for k,v in self.body.items() if k!='consent'}
        body.update(action='gmail_check',revision=account['revision'],connection_binding=mail.connection(account)['binding'])
        with patch.object(google,'call') as read,patch.object(mail,'dispatch') as send:
            self.assertEqual(self.call(body).status_code,409)
            read.assert_not_called();send.assert_not_called()

    def test_read_only_reauthorization_can_reconcile_only_original_sender(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):
            draft=self.call().json['email_draft']
        with self.service.database() as c:
            account=self.service.account(c,'one')
            account['google_connection'].update(generation='reauthorized',scopes=[google.GMAIL_SCOPE])
            self.service.save(c,'one',account)
        body={k:v for k,v in self.body.items() if k!='consent'}
        body.update(action='gmail_check',revision=account['revision'],connection_binding=mail.connection(account)['binding'])
        headers={'Message-ID':draft['message_id'],'From':draft['sender'],'To':draft['to'],'Subject':draft['subject']}
        message={'labelIds':['SENT'],'payload':{'headers':[{'name':k,'value':v} for k,v in headers.items()]}}
        with patch.object(mail,'dispatch') as send,patch.object(google,'call',side_effect=[{'messages':[{'id':'abc123'}]},message]):
            result=self.call(body)
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json['email_draft']['state'],'sent')
            send.assert_not_called()
        for field in ('subject','client','email'):
            with self.service.database() as c:
                changed=copy.deepcopy(account);changed['google_connection'][field]='other@example.com'
                self.service.save(c,'one',changed)
            changed_body={**body,'revision':changed['revision'],'connection_binding':mail.connection(changed)['binding']}
            with patch.object(google,'call') as read,patch.object(mail,'dispatch') as send:
                self.assertEqual(self.call(changed_body).status_code,409)
                read.assert_not_called();send.assert_not_called()

    def test_second_confirmation_during_dispatch_does_not_send_again(self):
        def inflight(*args):
            self.assertEqual(self.call().json['email_draft']['state'],'dispatching')
            return 'abc123'
        with patch.object(mail,'dispatch',side_effect=inflight) as send:
            self.assertEqual(self.call().json['email_draft']['state'],'sent')
            self.assertEqual(send.call_count,1)

    def test_account_disabled_during_token_refresh_blocks_dispatch(self):
        def refresh(*args):
            with self.service.database() as c:
                a=self.service.account(c,'one');a['enabled']=False;self.service.save(c,'one',a)
            return 'fixture-access','g'
        with patch.object(google,'access',side_effect=refresh),patch.object(mail,'dispatch') as send:
            self.assertEqual(self.call().status_code,409)
            send.assert_not_called()

    def test_wrong_sender_readback_cannot_claim_success(self):
        with patch.object(mail,'dispatch',side_effect=TimeoutError()):draft=self.call().json['email_draft']
        body={k:v for k,v in self.body.items() if k!='consent'};body['action']='gmail_check'
        headers={'Message-ID':draft['message_id'],'From':'other@example.com','To':draft['to'],'Subject':draft['subject']}
        message={'labelIds':['SENT'],'payload':{'headers':[{'name':k,'value':v} for k,v in headers.items()]}}
        with patch.object(mail,'dispatch') as send,patch.object(google,'call',side_effect=[{'messages':[{'id':'abc123'}]},message]):
            self.assertEqual(self.call(body).json['email_draft']['state'],'uncertain');send.assert_not_called()

    def test_draft_projection_does_not_send(self):
        with patch.object(mail,'dispatch') as send:
            snapshot=fixture.Sessions.call(self).json
        self.assertEqual(snapshot['turns'][0]['email_draft']['to'],self.payload['to'])
        self.assertTrue(snapshot['gmail']['sendable']);send.assert_not_called()


class CopyRecipients(unittest.TestCase):
    setUp=Outbox.setUp
    call=Outbox.call

    def copies(self):
        self.payload.update(cc=['copy@example.com'],bcc=['hidden@example.com'])
        _,self.draft=mail.extract('<guduu_email_draft>'+json.dumps(self.payload)+'</guduu_email_draft>',True)
        with self.service.database() as c:
            row=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',('one',self.identity)).fetchone()
            doc=self.service.unseal('one',self.identity,row['document']);doc['email_draft']=self.draft
            mail.save(self.service,c,'one',self.body,doc)
        self.body.update(draft_revision=self.draft['revision'],recipient_review=mail.recipients(self.draft))

    def test_old_client_or_changed_recipient_confirmation_cannot_send(self):
        self.copies()
        missing={k:v for k,v in self.body.items() if k!='recipient_review'}
        wrong={**self.body,'recipient_review':{'to':self.payload['to'],'cc':[],'bcc':[]}}
        with patch.object(mail,'dispatch') as send:
            self.assertEqual(self.call(missing).status_code,409)
            self.assertEqual(self.call(wrong).status_code,409)
            send.assert_not_called()

    def test_wire_contains_exact_cc_and_bcc_and_dispatches_once(self):
        import base64
        from email import message_from_bytes
        self.copies()
        with patch.object(mail,'dispatch',return_value='abc123') as send:
            self.assertEqual(self.call().json['email_draft']['state'],'sent')
            self.assertEqual(self.call().json['email_draft']['state'],'sent')
        self.assertEqual(send.call_count,1)
        raw=send.call_args.args[1];message=message_from_bytes(base64.urlsafe_b64decode(raw+'='*(-len(raw)%4)))
        self.assertEqual(message['To'],self.payload['to'])
        self.assertEqual(message['Cc'],'copy@example.com')
        self.assertEqual(message['Bcc'],'hidden@example.com')

    def check(self, headers):
        body={k:v for k,v in self.body.items() if k not in ('consent','recipient_review')};body['action']='gmail_check'
        message={'labelIds':['SENT'],'payload':{'headers':[{'name':k,'value':v} for k,v in headers.items()]}}
        with patch.object(mail,'dispatch') as send,patch.object(google,'call',side_effect=[{'messages':[{'id':'abc123'}]},message]):
            result=self.call(body);send.assert_not_called()
        return result.json['email_draft']['state']

    def test_readback_requires_full_recipient_set_and_never_resends(self):
        self.copies()
        with patch.object(mail,'dispatch',side_effect=TimeoutError()) as send:
            draft=self.call().json['email_draft']
            self.call();self.assertEqual(send.call_count,1)
        headers={'Message-ID':draft['message_id'],'From':draft['sender'],'To':draft['to'],'Subject':draft['subject'],'Cc':'copy@example.com'}
        self.assertEqual(self.check(headers),'uncertain')
        self.assertEqual(self.check({**headers,'Bcc':'wrong@example.com'}),'uncertain')
        self.assertEqual(self.check({**headers,'Bcc':'hidden@example.com'}),'sent')

    def test_validation_and_revision_cover_all_recipients(self):
        good={**self.payload,'cc':['copy@example.com'],'bcc':['hidden@example.com']}
        self.assertTrue(mail.valid(good))
        for bad in ({**good,'cc':['copy@example.com\r\nBcc: injected@example.com']},
                    {**good,'cc':[self.payload['to']]}, {**good,'bcc':['COPY@example.com']},
                    {**good,'cc':['a%d@example.com'%i for i in range(20)]},
                    {**good,'bcc':'hidden@example.com'}):
            self.assertFalse(mail.valid(bad))
        _,draft=mail.extract('<guduu_email_draft>'+json.dumps(good)+'</guduu_email_draft>',True)
        self.assertNotEqual(draft['revision'],self.draft['revision'])


class DraftValidation(unittest.TestCase):
    def test_unrequested_malformed_and_header_injection_never_create_draft(self):
        good={'to':'recipient@example.com','subject':'Review','body':'test'}
        text='<guduu_email_draft>'+json.dumps(good)+'</guduu_email_draft>'
        self.assertIsNone(mail.extract(text,False)[1])
        for bad in ({**good,'to':'a@example.com\r\nBcc: b@example.com'},{**good,'subject':'Hello\nBcc: x@example.com'},{**good,'bcc':'extra@example.com'}):
            self.assertFalse(mail.valid(bad))
        self.assertIsNone(mail.extract(text+text,True)[1])


class DraftConversation(unittest.TestCase):
    def test_real_chat_handler_creates_review_card_without_sending(self):
        from test_main_ai_p0 import ChatP0
        ChatP0.setUp(self)
        self.addCleanup(lambda: None)
        with patch.object(mail,'dispatch') as send:
            reply='Review this draft<guduu_email_draft>'+json.dumps({'to':'recipient@example.com','subject':'Review','body':'Please review.'})+'</guduu_email_draft>'
            row,_=ChatP0.send(self,'Draft an email to recipient@example.com',reply,choice={**fixture.service.conversation_judgment.fallback(),'email_compose':True})
            self.assertEqual(row['email_draft']['state'],'draft')
            self.assertNotIn('guduu_email_draft',row['reply']);send.assert_not_called()
    call=fixture.Sessions.call
    state=fixture.Sessions.state
