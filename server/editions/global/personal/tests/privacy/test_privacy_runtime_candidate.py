# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Run separately in the pinned image/interpreter, never with runtime fixture stubs."""
import asyncio
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch


def denied(*args,**kwargs):raise AssertionError('NETWORK_DISABLED')

class ActualRuntimeTests(unittest.TestCase):
    def test_actual_sdk_guard_pause_rewrite_and_settlement(self):
        import httpx
        import httpx2
        from guduu_personal.models import runtime
        from guduu_personal.privacy import privacy_boundary as boundary
        from guduu_personal.privacy import privacy_tasks
        from guduu_personal.models.native_provider import LLMSettings
        from guduu_personal.models.native_provider import Message
        from guduu_personal.billing.usage_transport import MeteredCall
        from guduu_personal.billing.weekly_usage import Journal
        self.assertEqual(importlib.metadata.version('httpx'),'0.28.1')
        self.assertEqual(importlib.metadata.version('httpx2'),'2.16.0')
        self.assertEqual(importlib.metadata.version('openai'),'3.39.0')
        self.assertEqual(importlib.metadata.version('pydantic'),'2.14.1')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);token=root/'gateway-token';token.write_text('synthetic-'+'x'*40);token.chmod(0o600)
            journal=Journal(root/'ledger.db');journal.install();sent=[];consumed=[]
            raw_client=httpx.Client
            def gateway(request):
                self.assertEqual(str(request.url),'http://127.0.0.1:18746/v3/egress/consume')
                body=json.loads(request.content);consumed.append(body)
                payload=body['payload'];payload['messages'][0]['content']='sanitized fixture'
                data=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
                return httpx.Response(200,json={'schema':'sovereign-egress-v1','cloud_sent':False,'payload':payload,'digest':hashlib.sha256(data).hexdigest()})
            def provider(request):
                sent.append(json.loads(request.content))
                return httpx2.Response(200,json={'id':'fixture','object':'chat.completion','created':1,'model':'fixture','choices':[{'index':0,'message':{'role':'assistant','content':'synthetic response'},'finish_reason':'stop'}],'usage':{'prompt_tokens':10,'completion_tokens':2,'total_tokens':12}})
            async def attempt(pause,headers=False):
                meter=MeteredCall(journal,'personal','owner',task='original',purpose='dialogue',model='fixture')
                llm=runtime.SingleCall(LLMSettings(provider='openai',base_url='https://provider.invalid/v1',api_key='synthetic',model='fixture',max_tokens=100,stream=False,max_retries=0,vision='off',extra_headers={'x-private':'fixture'} if headers else {}),meter=meter)
                llm.client._client._transport=httpx2.MockTransport(provider);llm.client._client._mounts={}
                boundary.install_sdk_guard(llm.client._client)
                try:
                    with patch.object(privacy_tasks,'preflight',side_effect=privacy_tasks.PrivacyPause({}) if pause else None):
                        if headers:
                            with self.assertRaisesRegex(RuntimeError,'HEADERS_UNSUPPORTED'):await llm.ask([Message(role='user',content='private fixture')])
                        elif pause:
                            with self.assertRaises(privacy_tasks.PrivacyPause):await llm.ask([Message(role='user',content='private fixture')])
                        else:
                            answer=await llm.ask([Message(role='user',content='private fixture')]);self.assertEqual(answer.content,'synthetic response')
                finally:await llm.close()
            with patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','GUDUU_REQUIRE_PRIVACY_DEVICE':'0','GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':str(token)}),patch.object(socket.socket,'connect',denied),patch.object(socket,'getaddrinfo',denied),patch.object(boundary._httpx,'Client',side_effect=lambda **kwargs:raw_client(transport=httpx.MockTransport(gateway))):
                boundary.bind_actor('owner','node')
                try:
                    asyncio.run(attempt(False,headers=True));self.assertFalse(sent)
                    asyncio.run(attempt(True));self.assertEqual(journal.read('personal','owner')['total_calls'],0);self.assertFalse(sent)
                    asyncio.run(attempt(False));self.assertEqual(len(consumed),1);self.assertEqual(len(sent),1)
                    self.assertEqual(sent[0]['messages'][0]['content'],'sanitized fixture')
                    self.assertEqual(journal.read('personal','owner')['used_units'],18);self.assertEqual(journal.read('personal','owner')['held_units'],0)
                finally:boundary.clear_scope()

if __name__=='__main__':
    # Deny sockets even during imports, before any synthetic client is constructed.
    with patch.object(socket.socket,'connect',denied),patch.object(socket,'getaddrinfo',denied):unittest.main()
