# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64
import copy
import hashlib
import json
import unittest
from unittest.mock import patch
from guduu_personal.files import attachments
from guduu_personal.connectors import gmail_attachments as files
from guduu_personal.connectors import gmail_outbox as mail
from guduu_personal.connectors import google_connection as google
import test_gmail_outbox as fixture


class MailAttachments(unittest.TestCase):
    def setUp(self):
        fixture.Outbox.setUp(self)
        with self.service.database() as c:
            attachments.install(c);c.execute("DELETE FROM attachments")

    call = fixture.Outbox.call

    def attach(self):
        self.raw = b'# Owner file\nExact original bytes.\n'
        self.file = dict(id='a'*32,name='Review.md',size=len(self.raw),digest=hashlib.sha256(self.raw).hexdigest(),original=base64.b64encode(self.raw).decode())
        _,self.draft=mail.extract('<guduu_email_draft>'+json.dumps({**self.payload,'attachments':[self.file['id']]})+'</guduu_email_draft>',True,[self.file])
        self.assertIsNotNone(self.draft)
        with self.service.database() as c:
            attachments.install(c)
            c.execute('INSERT INTO attachments VALUES(?,?,?,?,?,?)',('one',self.file['id'],self.thread,self.identity,0,self.service.seal('one','attachment:'+self.file['id'],self.file)))
            doc,_=mail.load(self.service,c,'one',self.body);doc['email_draft']=self.draft;mail.save(self.service,c,'one',self.body,doc)
        self.body.update(draft_revision=self.draft['revision'],attachment_review=self.draft['attachments'])

    def test_originals_require_exact_confirmation_and_send_once(self):
        self.attach()
        old={k:v for k,v in self.body.items() if k!='attachment_review'}
        with patch.object(mail,'dispatch',return_value='abc123') as send:
            self.assertEqual(self.call(old).status_code,409)
            self.assertEqual(self.call({**self.body,'attachment_review':[]}).status_code,409)
            send.assert_not_called()
            self.assertEqual(self.call().json['email_draft']['state'],'sent')
            self.call();self.assertEqual(send.call_count,1)
        raw=send.call_args.args[1]
        self.assertTrue(files.matches(base64.urlsafe_b64decode(raw+'='*(-len(raw)%4)),self.draft['attachments']))

    def test_reviewed_images_and_office_files_cannot_be_mailed(self):
        self.attach()
        for metadata in (
            {'privacy_reviewed': True},
            {'kind': 'image', 'name': 'Reviewed-image.png', 'image': 'data:image/png;base64,AAAA'},
            {'kind': 'text', 'name': 'Reviewed-office.pdf', 'source_format': 'xlsx'},
        ):
            item = {**self.file, **metadata}
            self.assertEqual(files.available([item]), [])
            review = [{key: item[key] for key in files.FIELDS}]
            with self.service.database() as c:
                c.execute('UPDATE attachments SET document=? WHERE actor=? AND id=?',
                          (self.service.seal('one', 'attachment:'+item['id'], item), 'one', item['id']))
                with self.assertRaises(self.service.Rejected):
                    files.load(self.service, c, 'one', self.body, review)
        ordinary = {**self.file, 'name': 'Reviewed-image.png', 'kind': 'image',
                    'image': 'data:image/jpeg;base64,AAAA'}
        self.assertEqual(len(files.available([ordinary])), 1)

    def test_missing_replaced_foreign_or_extracted_files_never_dispatch(self):
        self.attach()
        for change in ('digest','original','source_turn','privacy_av','actor','thread','turn_id','missing'):
            with self.service.database() as c:
                c.execute('DELETE FROM attachments')
                value=copy.deepcopy(self.file)
                if change=='privacy_av':value['privacy_av']=True
                if change=='digest':value['digest']='b'*64
                if change=='original':value['original']=base64.b64encode(b'changed').decode()
                if change=='source_turn':value['source_turn']='foreign'
                if change!='missing':
                    c.execute('INSERT INTO attachments VALUES(?,?,?,?,?,?)',('two' if change=='actor' else 'one',value['id'],'foreign' if change=='thread' else self.thread,'foreign' if change=='turn_id' else self.identity,0,self.service.seal('one','attachment:'+value['id'],value)))
            with patch.object(mail,'dispatch') as send:
                self.assertEqual(self.call().status_code,409,change);send.assert_not_called()

    def test_unknown_readback_checks_attachment_bytes_and_never_resends(self):
        self.attach()
        with patch.object(mail,'dispatch',side_effect=TimeoutError()) as send:
            draft=self.call().json['email_draft'];self.call();self.assertEqual(send.call_count,1)
        body={k:v for k,v in self.body.items() if k not in ('consent','attachment_review')};body['action']='gmail_check'
        headers={'Message-ID':draft['message_id'],'From':draft['sender'],'To':draft['to'],'Subject':draft['subject']}
        message={'labelIds':['SENT'],'payload':{'headers':[{'name':k,'value':v} for k,v in headers.items()]}}
        original=mail.wire(draft,draft['sender'],draft['message_id'],[(self.file,self.raw)])
        original=base64.urlsafe_b64decode(original+'='*(-len(original)%4))
        for raw,expected in [(b'not the original','uncertain'),(original,'sent')]:
            with patch.object(google,'call',side_effect=[{'messages':[{'id':'abc123'}]},message]),patch.object(mail,'original_message',return_value=raw),patch.object(mail,'dispatch') as send:
                self.assertEqual(self.call(body).json['email_draft']['state'],expected);send.assert_not_called()

    def test_model_can_only_select_current_original_upload_ids(self):
        self.attach()
        for ids in (['unknown'],[self.file['id']]*2,[self.file['id']]*4,[{'name':'fake'}]):
            reply='<guduu_email_draft>'+json.dumps({**self.payload,'attachments':ids})+'</guduu_email_draft>'
            self.assertIsNone(mail.extract(reply,True,[self.file])[1])
        for kind in ('audio','video'):
            self.assertEqual(files.available([{**self.file,'kind':kind,'privacy_av':True}]),[])
        self.assertEqual(files.available([{**self.file,'original':''}]),[])
        self.assertEqual(files.available([{**self.file,'source_turn':'old'}]),[])
        self.assertFalse(files.valid([{**self.draft['attachments'][0],'name':'bad\r\nname'}]))
        self.assertFalse(files.valid([{**self.draft['attachments'][0],'size':True}]))
        self.assertFalse(files.valid([{**self.draft['attachments'][0],'id':format(i,'032x'),'size':4*1024*1024} for i in range(3)]))

    def test_filename_only_or_changed_bytes_do_not_verify(self):
        self.attach()
        encoded=mail.wire(self.draft,'owner@example.com','<fixture>',[(self.file,b'changed')])
        self.assertFalse(files.matches(base64.urlsafe_b64decode(encoded+'='*(-len(encoded)%4)),self.draft['attachments']))

    def test_real_chat_handler_binds_upload_to_new_draft_without_sending(self):
        self.attach()
        with self.service.database() as c:
            c.execute("UPDATE attachments SET turn_id='' WHERE actor='one'")
            row=c.execute("SELECT document FROM attachments WHERE actor='one'").fetchone()
            value=self.service.unseal('one','attachment:'+self.file['id'],row['document'])
            value.update(kind='text',text='Exact original bytes.',characters=21)
            c.execute("UPDATE attachments SET document=? WHERE actor='one'",(self.service.seal('one','attachment:'+self.file['id'],value),))
        state=fixture.fixture.Sessions.call(self).json
        reply='<guduu_email_draft>'+json.dumps({**self.payload,'attachments':[self.file['id']]})+'</guduu_email_draft>'
        captured=[]
        async def generate(*args,**kwargs):
            captured.append(kwargs['cooperation_prompt']);return reply,{}
        decision={**self.service.conversation_judgment.fallback(),'email_compose':True}
        with patch.object(self.service,'generate',generate),patch.object(self.service.conversation_judgment,'choose',return_value=decision),patch.object(mail,'dispatch') as send:
            result=self.call(dict(action='send',revision=state['revision'],thread=self.thread,id='e'*32,text='Draft an email to recipient@example.com with the attached original file',consent=True,attachments=[self.file['id']]))
            self.assertEqual(result.status_code,200,result.json)
            turn=next(v for v in result.json['turns'] if v['id']=='e'*32)
            self.assertEqual(turn['email_draft']['attachments'],self.draft['attachments'])
            self.assertIn(self.file['id'],captured[0]);send.assert_not_called()
