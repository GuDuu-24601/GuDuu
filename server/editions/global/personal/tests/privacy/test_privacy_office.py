# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64,hashlib,json,os,stat,struct,unittest
from types import SimpleNamespace
from unittest.mock import patch,MagicMock
from guduu_personal.office import office_broker_client as client
from guduu_personal.privacy import privacy_office_review as review

class OfficeTests(unittest.TestCase):
    def setUp(self):
        import test_sessions
        self.host=test_sessions.service;self.case=test_sessions.Sessions();self.case.setUp();self.addCleanup(self.case.doCleanups)
        state=self.case.state();self.base={'revision':state['revision'],'thread':state['thread']}
        self.raw=b'synthetic Office';self.pdf=b'%PDF-synthetic test'
        self.output={'schema':'guduu-office-v1','format':'pdf','data':base64.b64encode(self.pdf).decode(),'size':len(self.pdf),'digest':hashlib.sha256(self.pdf).hexdigest(),'source_digest':hashlib.sha256(self.raw).hexdigest(),'text':'synthetic@example.invalid budget 20','pages':1}
    def prepare(self):
        with patch.object(client,'convert',return_value=self.output):
            response=self.case.call({**self.base,'action':'privacy_office_prepare','format':'xlsx','data':base64.b64encode(self.raw).decode()})
        self.assertEqual(response.status_code,200,response.get_data(as_text=True));return response.get_json()['privacy_office']
    def test_review_confirm_attach_preserves_exact_pdf_and_text(self):
        v=self.prepare();body={**self.base,'id':v['id'],'digest':v['digest']}
        self.assertFalse(v['cloud_sent']);self.assertFalse(v['external_send_permit'])
        self.assertEqual(self.case.call({**body,'action':'privacy_office_attach'}).status_code,409)
        self.assertEqual(self.case.call({**body,'action':'privacy_office_confirm','reviewed':False}).status_code,409)
        self.assertEqual(self.case.call({**body,'action':'privacy_office_confirm','reviewed':True}).status_code,200)
        for _ in range(2):
            result=self.case.call({**body,'action':'privacy_office_attach'});self.assertEqual(result.status_code,200);self.assertEqual(len(result.get_json()['attachments']),1)
        with self.host.database() as c:
            saved=c.execute('SELECT document FROM attachments WHERE actor=? AND id=?',('one',v['id'])).fetchone()[0];self.assertNotIn(self.output['text'],saved)
            doc=self.host.unseal('one','attachment:'+v['id'],saved)
            self.assertEqual(doc['text'],self.output['text']);self.assertEqual(base64.b64decode(doc['original']),self.pdf);self.assertEqual(doc['kind'],'text');self.assertNotIn('image',doc)
    def test_changed_owner_thread_digest_expiry_and_replacement_denied(self):
        v=self.prepare();body={**self.base,'id':v['id'],'digest':v['digest'],'action':'privacy_office_confirm','reviewed':True}
        for key,value in [('thread','wrong'),('revision','wrong'),('digest','wrong')]:self.assertEqual(self.case.call({**body,key:value}).status_code,409)
        with patch.object(review.time,'time',return_value=v['expires_at']):self.assertEqual(self.case.call(body).status_code,409)
        self.assertEqual(self.case.call(body,actor='two').status_code,409)
        self.prepare();self.assertEqual(self.case.call(body).status_code,409)
        with self.host.database() as c:
            self.assertIsNone(c.execute('SELECT document FROM privacy_office_reviews WHERE actor=?',('two',)).fetchone())
    def test_failed_converter_does_not_store_preview_or_fallback(self):
        with patch.object(client,'convert',side_effect=RuntimeError('OFFICE_BROKER_UNAVAILABLE')):
            r=self.case.call({**self.base,'action':'privacy_office_prepare','format':'pptx','data':'YWJj'});self.assertEqual(r.status_code,409)
        self.assertEqual(self.case.call({**self.base,'action':'privacy_office_status'}).status_code,409)
    def test_current_account_rechecked_after_conversion(self):
        def changed(*args):
            with self.host.database() as c:
                a=self.host.account(c,'one');a['revision']='changed';self.host.save(c,'one',a)
            return self.output
        with patch.object(client,'convert',side_effect=changed):
            r=self.case.call({**self.base,'action':'privacy_office_prepare','format':'docx','data':'YWJj'});self.assertEqual(r.status_code,409)
    def test_client_only_private_unix_socket_and_exact_digest(self):
        socket=MagicMock();socket.__enter__.return_value=socket
        info=SimpleNamespace(st_mode=stat.S_IFSOCK|0o600,st_uid=os.geteuid())
        with patch.dict(os.environ,{'GUDUU_OFFICE_BROKER_SOCKET':'/private/broker.sock'}),patch.object(client.os,'lstat',return_value=info),patch.object(client.socket,'socket',return_value=socket) as factory,patch.object(client,'receive',return_value=self.output):
            self.assertEqual(client.convert(self.raw,'xlsx'),self.output)
            factory.assert_called_once_with(client.socket.AF_UNIX,client.socket.SOCK_STREAM);socket.connect.assert_called_once_with('/private/broker.sock')
            with patch.object(client,'receive',return_value={**self.output,'digest':'wrong'}):
                with self.assertRaises(RuntimeError):client.convert(self.raw,'xlsx')
        with patch.dict(os.environ,{'GUDUU_OFFICE_BROKER_SOCKET':'/private/broker.sock'}),patch.object(client.os,'lstat',return_value=SimpleNamespace(st_mode=stat.S_IFSOCK|0o666,st_uid=os.geteuid())),patch.object(client.socket,'socket') as factory:
            with self.assertRaises(RuntimeError):client.convert(self.raw,'xlsx')
            factory.assert_not_called()
    def test_no_broker_preserves_required_mode_refusal(self):
        from guduu_personal.office import office_pdf
        with patch.dict(os.environ,{'GUDUU_OFFICE_BROKER_SOCKET':'','GUDUU_REQUIRE_LOCAL_PRIVACY':'1'}),patch.object(office_pdf.subprocess,'Popen') as run:
            with self.assertRaises(RuntimeError):office_pdf.convert(self.raw,'docx')
            run.assert_not_called()
    def test_generated_export_uses_configured_broker_without_subprocess(self):
        from guduu_personal.office import office_pdf
        with patch.dict(os.environ,{'GUDUU_OFFICE_BROKER_SOCKET':'/private/broker.sock','GUDUU_REQUIRE_LOCAL_PRIVACY':'1'}),patch.object(client,'convert',return_value=self.output) as convert,patch.object(office_pdf.subprocess,'Popen') as run:
            self.assertEqual(office_pdf.convert(self.raw,'xlsx'),self.pdf);convert.assert_called_once_with(self.raw,'xlsx');run.assert_not_called()
    def test_frame_limits_reject_before_reading_body(self):
        stream=MagicMock();stream.recv.return_value=struct.pack('!I',client.LIMIT+1)
        with self.assertRaises(ValueError):client.receive(stream)
        stream.recv.assert_called_once_with(4)
