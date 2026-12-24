# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import base64,hashlib,io,json,os,struct,unittest,wave
from unittest.mock import patch
import privacy_av_worker as worker
from guduu_personal.files import media_broker_client as broker
from guduu_personal.privacy import privacy_av_review as review


def audio():
    result=io.BytesIO()
    with wave.open(result,'wb') as target:
        target.setnchannels(1);target.setsampwidth(2);target.setframerate(8000);target.writeframes(struct.pack('<h',1234)*8000)
    return result.getvalue()


class AVTests(unittest.TestCase):
    def test_mute_preserves_unselected_samples_and_removes_metadata(self):
        raw=audio();out,info=worker.mute(raw,[[0.25,0.5]])
        with wave.open(io.BytesIO(out),'rb') as result:pcm=result.readframes(result.getnframes())
        self.assertEqual(pcm[:4000],struct.pack('<h',1234)*2000)
        self.assertEqual(pcm[4000:8000],bytes(4000));self.assertEqual(pcm[8000:],struct.pack('<h',1234)*4000)
        self.assertEqual(info['duration'],1);self.assertEqual(out[:4],b'RIFF')
    def test_invalid_intervals_and_formats_refused(self):
        for spans in ([],[[False,1]],[[0,2]],[[1,0]],[[0,float('nan')]],[[0,'1']],[[0,1,'extra']]):
            with self.subTest(spans=spans),self.assertRaises(ValueError):worker.mute(audio(),spans)
        with self.assertRaises(Exception):worker.mute(b'not audio',[[0,1]])
        with self.assertRaises(ValueError):worker.transform({'format':'wav','data':base64.b64encode(audio()).decode(),'edits':[[0,1]],'command':'ignored?'})
    def test_video_non_mp4_never_starts_decoder(self):
        with patch.object(worker.subprocess,'run') as run:
            with self.assertRaises(ValueError):worker.video(b'https://private.invalid',[[0,0,10,10]])
            run.assert_not_called()
    def test_missing_broker_has_no_network_or_subprocess_fallback(self):
        with patch.dict(os.environ,{'GUDUU_MEDIA_BROKER_SOCKET':''}),patch.object(broker.socket,'socket') as connect:
            with self.assertRaises(RuntimeError):broker.convert(audio(),'wav',[[0,1]])
            connect.assert_not_called()


class AVReviewTests(unittest.TestCase):
    def setUp(self):
        import test_sessions
        self.case=test_sessions.Sessions();self.case.setUp();self.addCleanup(self.case.doCleanups);self.host=test_sessions.service
        state=self.case.state();self.base={'thread':state['thread'],'revision':state['revision']}
        self.raw=audio();self.output=worker.transform({'format':'wav','data':base64.b64encode(self.raw).decode(),'edits':[[0,0.5]]})
    def prepare(self):
        with patch.object(broker,'convert',return_value=self.output):
            r=self.case.call({**self.base,'action':'privacy_av_prepare','format':'wav','data':base64.b64encode(self.raw).decode(),'edits':[[0,0.5]]})
        self.assertEqual(r.status_code,200,r.get_data(as_text=True));return r.get_json()['privacy_av']
    def test_encrypted_review_confirmation_is_not_external_permission(self):
        v=self.prepare()
        with self.host.database() as c:
            raw=c.execute('SELECT document FROM privacy_av_reviews WHERE actor=?',('one',)).fetchone()[0]
            self.assertNotIn(v['data'],raw)
        b={**self.base,'action':'privacy_av_confirm','id':v['id'],'digest':v['digest'],'reviewed':False}
        self.assertEqual(self.case.call(b).status_code,409)
        r=self.case.call({**b,'reviewed':True});self.assertEqual(r.status_code,200);value=r.get_json()['privacy_av']
        self.assertEqual(value['state'],'approved');self.assertFalse(value['external_send_permit']);self.assertFalse(value['cloud_sent'])
        self.assertEqual(self.case.state()['turns'],[])
    def test_owner_revision_digest_expiry_replacement_rejected(self):
        v=self.prepare();b={**self.base,'action':'privacy_av_confirm','id':v['id'],'digest':v['digest'],'reviewed':True}
        for key in ('thread','revision','digest','id'):
            self.assertEqual(self.case.call({**b,key:'wrong'}).status_code,409)
        self.assertEqual(self.case.call(b,actor='two').status_code,409)
        with patch.object(review.time,'time',return_value=v['expires_at']):self.assertEqual(self.case.call(b).status_code,409)
        self.prepare();self.assertEqual(self.case.call(b).status_code,409)
    def test_failed_conversion_does_not_create_preview(self):
        with patch.object(broker,'convert',side_effect=RuntimeError('offline')):
            r=self.case.call({**self.base,'action':'privacy_av_prepare','format':'wav','data':base64.b64encode(self.raw).decode(),'edits':[[0,1]]})
        self.assertEqual(r.status_code,409)
        self.assertEqual(self.case.call({**self.base,'action':'privacy_av_status'}).status_code,409)
    def test_revision_rechecked_after_job(self):
        def changed(*args):
            with self.host.database() as c:
                a=self.host.account(c,'one');a['revision']='changed';self.host.save(c,'one',a)
            return self.output
        with patch.object(broker,'convert',side_effect=changed):
            r=self.case.call({**self.base,'action':'privacy_av_prepare','format':'wav','data':base64.b64encode(self.raw).decode(),'edits':[[0,1]]})
        self.assertEqual(r.status_code,409)

    def test_attach_requires_full_gateway_and_exact_approved_bytes(self):
        v=self.prepare();b={**self.base,'id':v['id'],'digest':v['digest']}
        with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'0'}):
            self.assertEqual(self.case.call({**b,'action':'privacy_av_attach'}).status_code,409)
        with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1'}):
            self.assertEqual(self.case.call({**b,'action':'privacy_av_attach'}).status_code,409)
            self.assertEqual(self.case.call({**b,'action':'privacy_av_confirm','reviewed':True}).status_code,200)
            for _ in range(2):self.assertEqual(self.case.call({**b,'action':'privacy_av_attach'}).status_code,200)
            with self.host.database() as c:
                row=c.execute('SELECT document FROM attachments WHERE actor=? AND id=?',('one',v['id'])).fetchone()
                item=self.host.unseal('one','attachment:'+v['id'],row[0]);self.assertEqual(item['audio'],'data:audio/wav;base64,'+v['data']);self.assertTrue(item['privacy_av'])
            # Disabling the gateway after attachment must not create a bypass.
        with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'0'}),patch.object(self.host,'model_settings') as settings:
            r=self.case.call({**self.base,'action':'send','id':'f'*32,'text':'Inspect audio','consent':True,'attachments':[v['id']]})
            self.assertEqual(r.status_code,409);settings.assert_not_called()

    def test_audio_routing_without_operator_compatibility_never_calls_platform(self):
        self.case.model.stop()
        from guduu_personal.privacy import privacy_boundary
        self.addCleanup(privacy_boundary.clear_scope)
        with patch.dict(os.environ,{'GUDUU_PRIVACY_AUDIO_MODELS':''}),patch.object(self.host,'platform_request') as platform:
            with self.assertRaises(self.host.Rejected):self.host.model_settings('one',{},'request',task='task',purpose='dialogue',has_audio=True)
            platform.assert_not_called()

    def test_managed_custom_audio_requires_compatible_model_before_funding(self):
        self.case.model.stop()
        from guduu_personal.privacy import privacy_boundary
        self.addCleanup(privacy_boundary.clear_scope)
        account = {'source':'custom','model':'unlisted'}
        with patch.dict(os.environ, {'GUDUU_PRIVACY_AUDIO_MODELS':'fixture'}), patch.object(self.host.model_access, 'authorize') as authorize:
            with self.assertRaises(self.host.Rejected) as error:
                self.host.model_settings('one',account,'request',task='task',purpose='dialogue',has_audio=True)
            self.assertEqual(error.exception.code,'ATTACHMENT_MODEL')
            authorize.assert_not_called()

    def test_audio_custom_route_requires_exact_declared_model(self):
        self.case.model.stop()
        from guduu_personal.privacy import privacy_boundary
        self.addCleanup(privacy_boundary.clear_scope)
        provider,endpoint=next(iter(self.host.PROVIDERS.items()))
        account={'source':'custom','provider':provider,'provider_endpoint':endpoint,'key':'synthetic','model':'fixture'}
        with patch.object(self.host.node_mode,'SELF_HOSTED',True),patch.dict(os.environ,{'GUDUU_PRIVACY_AUDIO_MODELS':'fixture'}),patch.object(self.host,'platform_request') as platform:
            cfg=self.host.model_settings('one',account,'request',task='task',purpose='dialogue',has_audio=True)
            self.assertEqual(cfg['model'],'fixture')
            with self.assertRaises(self.host.Rejected):self.host.model_settings('one',{**account,'model':'wrong'},'request',task='task',purpose='dialogue',has_audio=True)
            platform.assert_not_called()
