# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Unsupported media must fail before any irreversible dispatch bookkeeping."""
import ast
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
import httpx
from guduu_personal.privacy import privacy_boundary as boundary
from guduu_personal.privacy import privacy_http

class MediaProtectionTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':'unused'});env.start();self.addCleanup(env.stop)
        boundary.bind_actor('synthetic-owner','synthetic-node');self.addCleanup(boundary.clear_scope)
        self.url='https://provider.invalid/v1/chat/completions'
    def payloads(self):
        for kind,key in [('image_url','image_url'),('input_audio','input_audio'),('video_url','video_url'),('file','file')]:
            yield {'messages':[{'role':'user','content':[{'type':'text','text':'private fixture'},{'type':kind,key:{'url':'data:application/octet-stream;base64,AA=='}}]}]}
        yield {'messages':[{'role':'assistant','content':'text','audio':{'id':'private'}}]}
        yield {'messages':[{'role':'user','content':'text'}],'modalities':['text','audio']}
    def test_media_rejected_before_gateway_and_provider_sync(self):
        provider=Mock(return_value=httpx.Response(200));gateway=Mock()
        with patch.object(boundary._httpx,'Client',gateway),privacy_http.Client(transport=httpx.MockTransport(provider)) as client:
            for payload in self.payloads():
                with self.subTest(payload=payload),self.assertRaisesRegex(RuntimeError,'MEDIA_UN(SUPPORTED|APPROVED)'):client.post(self.url,json=payload)
        gateway.assert_not_called();provider.assert_not_called()
    def test_media_rejected_before_gateway_and_provider_async(self):
        async def run():
            provider=Mock(return_value=httpx.Response(200));gateway=Mock()
            with patch.object(boundary._httpx,'AsyncClient',gateway):
                async with privacy_http.AsyncClient(transport=httpx.MockTransport(provider)) as client:
                    for payload in self.payloads():
                        with self.assertRaisesRegex(RuntimeError,'MEDIA_UN(SUPPORTED|APPROVED)'):await client.post(self.url,json=payload)
            gateway.assert_not_called();provider.assert_not_called()
        asyncio.run(run())
    def test_image_generation_refusal_never_reserves_or_dispatches(self):
        from guduu_personal.files import image_generation
        meter=Mock()
        with self.assertRaisesRegex(RuntimeError,'MEDIA_UN(SUPPORTED|APPROVED)'):image_generation.generate({'_meter':meter},'synthetic','png',lambda:False)
        self.assertEqual(meter.mock_calls,[])
    def test_sdk_media_refusal_precedes_final_route_and_meter(self):
        tree=ast.parse((Path(__file__).resolve().parents[2] / 'guduu_personal/models/runtime.py').read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='SingleCall')
        method=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_ask')
        namespace={};exec(compile(ast.Module(body=[method],type_ignores=[]),'runtime.py','exec'),namespace)
        for payload in self.payloads():
            instance=SimpleNamespace(_wire_messages=lambda *a:payload['messages'],settings=SimpleNamespace(extra_body={k:v for k,v in payload.items() if k!='messages'}),final_route=Mock(),meter=Mock())
            with self.assertRaisesRegex(RuntimeError,'MEDIA_UN(SUPPORTED|APPROVED)'):asyncio.run(namespace['_ask'](instance,[]))
            instance.final_route.assert_not_called();self.assertEqual(instance.meter.mock_calls,[])
    def test_converter_never_starts_unsandboxed_child(self):
        from guduu_personal.office import office_pdf
        with patch.object(office_pdf.subprocess,'Popen') as child:
            with self.assertRaisesRegex(RuntimeError,'PATH_UNSUPPORTED'):office_pdf.convert(b'synthetic','docx')
        child.assert_not_called()
    def test_other_egress_paths_rejected_without_gateway(self):
        sent=Mock();gateway=Mock()
        with patch.object(boundary._httpx,'Client',gateway),privacy_http.Client(transport=httpx.MockTransport(sent)) as client:
            for method,path in [('POST','/images/generate'),('POST','/audio/transcriptions'),('POST','/files'),('GET','/download/private'),('POST','/chat.postMessage'),('POST','/messages/send'),('POST','/usage/reserve')]:
                with self.subTest(path=path),self.assertRaisesRegex(RuntimeError,'PATH_UNSUPPORTED'):
                    client.request(method,'https://external.invalid'+path,json={'text':'private fixture'})
        gateway.assert_not_called();sent.assert_not_called()
    def test_local_extracted_text_remains_reviewable_and_default_unchanged(self):
        boundary.require_text_payload({'messages':[{'role':'user','content':'locally extracted scan text'}]})
        with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'0'}):
            for payload in self.payloads():boundary.require_text_payload(payload)
            boundary.deny_media_egress()

    def test_video_data_disguised_as_image_never_reaches_gateway(self):
        payload={'messages':[{'role':'user','content':[{'type':'image_url','image_url':{'url':'data:video/mp4;base64,AAAA','detail':'low'}}]}]}
        with patch.object(boundary._httpx,'Client') as gateway,privacy_http.Client(transport=httpx.MockTransport(Mock())) as client:
            with self.assertRaises(RuntimeError):client.post(self.url,json=payload)
            gateway.assert_not_called()
    def test_unknown_media_and_tool_fields_rejected_before_routing(self):
        for value in ({'input_audio':{'data':'private'}},{'tools':[]},{'metadata':{'video':'private'}},{'stream':True}):
            with self.assertRaisesRegex(RuntimeError,'PAYLOAD_UNSUPPORTED'):boundary.require_text_payload({'messages':[{'role':'user','content':'text'}],**value})
        with self.assertRaisesRegex(RuntimeError,'PAYLOAD_UNSUPPORTED'):boundary.require_text_payload({'messages':[{'role':'user','content':'text','tool_calls':[]}]})
    def test_main_chat_video_denied_before_settings_and_account_mutation(self):
        import test_sessions
        case=test_sessions.Sessions();case.setUp();self.addCleanup(case.doCleanups);host=test_sessions.service
        state=case.state();before=state['revision']
        with patch.object(host.attachments,'selected',return_value=[{'kind':'video','id':'a'*32}]),patch.object(host,'model_settings') as settings:
            result=case.call({'action':'send','revision':before,'thread':state['thread'],'id':'b'*32,'text':'Inspect video','consent':True,'attachments':['a'*32]})
        self.assertEqual(result.status_code,409);self.assertIn('LOCAL_PRIVACY_MEDIA_UNSUPPORTED',result.get_data(as_text=True));settings.assert_not_called()
        self.assertEqual(case.state()['revision'],before);self.assertEqual(case.state()['turns'],[])
