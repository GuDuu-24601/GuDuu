# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from guduu_personal.privacy import privacy_http
from guduu_personal.privacy import privacy_boundary as boundary

class TransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        key=Path(self.tmp.name)/'token';key.write_text('synthetic-token-'+'x'*32);key.chmod(0o600)
        self.env=patch.dict(os.environ,{'GUDUU_REQUIRE_LOCAL_PRIVACY':'1','GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':str(key)})
        self.env.start();self.addCleanup(self.env.stop)
        token=boundary._scope.set('a'*64);self.addCleanup(lambda:boundary._scope.reset(token))
        self.target='https://provider.invalid/v1/chat/completions'
        self.payload={'model':'fixture','messages':[{'role':'system','content':'raw memory'},{'role':'user','content':'raw attachment'}]}
        self.safe={'model':'fixture','messages':[{'role':'system','content':'reviewed memory'},{'role':'user','content':'reviewed attachment'}]}
        self.sent=[]
    def test_public_feed_reads_pass_without_scope_and_carry_nothing_private(self):
        from guduu_personal.discovery import external_feed as feed
        boundary._scope.set(None)
        def reply(request):
            self.sent.append(request)
            return httpx.Response(200,content=b'<rss><channel/></rss>')
        for source in feed.SOURCES:
            with privacy_http.Client(transport=httpx.MockTransport(reply)) as client:
                client.get(source[3],headers={'Authorization':'Bearer private','Cookie':'a=b','X-Actor':'@me:test'})
            sent=self.sent.pop()
            self.assertEqual(str(sent.url),source[3])
            self.assertEqual({k:v for k,v in sent.headers.items() if k not in ('host',)},{k.lower():v for k,v in feed.HEADERS.items()})
    def test_public_feed_exception_covers_only_exact_plain_reads(self):
        from guduu_personal.discovery import external_feed as feed
        boundary._scope.set(None)
        url=feed.SOURCES[0][3]
        def reply(request):self.sent.append(request);return httpx.Response(200)
        for method,target,extra in [('POST',url,{}),('GET',url+'?q=private',{}),('GET',url+'/other',{}),('GET',url.replace('https','http'),{}),
                ('GET','https://news.google.com/rss/search?q=private',{}),('GET',url,{'content':b'private'})]:
            with self.subTest(method=method,target=target),privacy_http.Client(transport=httpx.MockTransport(reply)) as client:
                with self.assertRaises(RuntimeError):client.request(method,target,**extra)
        self.assertEqual(self.sent,[])
    def test_managed_policy_requires_pair_and_private_bridge(self):
        from guduu_personal.privacy import privacy_mode; from guduu_personal.privacy import privacy_pairing
        with patch.object(privacy_mode, 'MANAGED', True), patch.dict(os.environ, {
                'GUDUU_REQUIRE_LOCAL_PRIVACY':'0', 'GUDUU_REQUIRE_PRIVACY_DEVICE':'0',
                'GUDUU_PRIVACY_GATEWAY_TOKEN_FILE':'/tmp/wrong'}):
            self.assertTrue(boundary.required())
            self.assertTrue(privacy_pairing.required())
            self.assertEqual(privacy_mode.bridge_file(), '/dev/shm/guduu-privacy-bridge-token')

    def test_managed_policy_file_permissions_and_contents(self):
        from guduu_personal.privacy import privacy_mode
        from types import SimpleNamespace
        path = Path(self.tmp.name) / 'policy'
        self.assertFalse(privacy_mode._managed(path))
        path.write_bytes(b'v1\n')
        with patch('guduu_personal.privacy.privacy_mode.os.fstat', return_value=SimpleNamespace(st_uid=0, st_mode=0o100644)):
            self.assertTrue(privacy_mode._managed(path))
            path.write_bytes(b'v1\nextra')
            with self.assertRaises(RuntimeError):
                privacy_mode._managed(path)
        path.write_bytes(b'v1\n')
        for uid, mode in [(1, 0o100644), (0, 0o100666)]:
            with patch('guduu_personal.privacy.privacy_mode.os.fstat', return_value=SimpleNamespace(st_uid=uid, st_mode=mode)):
                with self.assertRaises(RuntimeError):
                    privacy_mode._managed(path)
        link = path.with_suffix('.link')
        link.symlink_to(path)
        with self.assertRaises(RuntimeError):
            privacy_mode._managed(link)

    def test_managed_route_reviews_model_and_rebinds_only_registered_ticket(self):
        import base64
        from unittest.mock import patch
        encode=lambda doc:base64.urlsafe_b64encode(json.dumps(doc).encode()).decode().rstrip('=')
        url='https://qa.invalid/v1'
        private={'secret':'synthetic'}
        claims={'actor':'owner','revision':'version','model_id':'opaque-row','policy_version':'policy'}
        with patch.object(boundary,'_routes',__import__('contextvars').ContextVar('routes',default={})):
            def register(request_id, **extra):
                doc=dict(claims, id=request_id, **extra)
                ticket='guduu-route.'+encode(doc)+'.'+'f'*64
                route=dict(model=ticket,actual_model='provider/model',revision=doc['revision'],model_id=doc['model_id'])
                boundary.remember_platform_route(route, private, encode({'actor':'owner','id':request_id}), url)
                return httpx.Request('POST',url+'/chat/completions',json=dict(self.payload,model=ticket))
            one=register('a'*32)
            two=register('b'*32)
            a=boundary.envelope(one);b=boundary.envelope(two)
            self.assertEqual(a,b)
            self.assertEqual(a['payload']['model'],'provider/model')
            self.assertNotIn('guduu-route.',json.dumps(a))
            self.assertNotEqual(boundary.permit_identity(one,a),boundary.permit_identity(two,b))
            self.assertNotEqual(boundary.envelope(register('c'*32,profile='private_dialogue'))['scope'],a['scope'])
            raw=json.dumps(a['payload'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
            reply=httpx.Response(200,json={'schema':'sovereign-egress-v1','cloud_sent':False,'payload':a['payload'],'digest':hashlib.sha256(raw).hexdigest()})
            self.assertEqual(json.loads(boundary.rewrite(two,reply).content)['model'],json.loads(two.content)['model'])
            # Exercise consumption and the final transport with a masked response.
            reviewed = dict(b['payload'], messages=self.safe['messages'])
            raw = json.dumps(reviewed, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
            def consume(request):
                self.assertEqual(json.loads(request.content), b)
                return httpx.Response(200, json={'schema':'sovereign-egress-v1', 'cloud_sent':False,
                    'payload':reviewed, 'digest':hashlib.sha256(raw).hexdigest()})
            original = httpx.Client
            with patch.object(boundary._httpx, 'Client', side_effect=lambda **kw:original(transport=httpx.MockTransport(consume), **kw)):
                permit = boundary.consume_for_dispatch(str(two.url), {}, json.loads(two.content))
            transport = boundary.GuardedAsyncTransport(httpx.MockTransport(self.provider))
            try:
                self.assertNotIn('guduu-route.', permit[1].text)
                boundary.install_permit(permit)
                asyncio.run(transport.handle_async_request(two))
                self.assertEqual(len(self.sent), 1)
                self.assertEqual(json.loads(self.sent[0].content),
                                 dict(reviewed, model=json.loads(two.content)['model']))
                with self.assertRaisesRegex(RuntimeError, 'LOCAL_PRIVACY_REVIEW_SPENT'):
                    asyncio.run(transport.handle_async_request(two))
                self.assertEqual(len(self.sent), 1)
            finally:
                boundary.clear_permit()
            with self.assertRaises(RuntimeError):
                boundary.envelope(httpx.Request('POST',self.target,json=json.loads(two.content)))
            with self.assertRaises(RuntimeError):
                boundary.envelope(httpx.Request('POST',url+'/chat/completions',json=dict(self.payload,model='guduu-route.unregistered')))
            boundary.clear_scope()
            with self.assertRaises(RuntimeError):
                boundary.envelope(two)

    def gateway(self,request):
        body=json.loads(request.content);self.assertEqual(body['payload'],self.payload)
        self.assertNotIn('Bearer provider-secret',request.content.decode())
        raw=json.dumps(self.safe,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        return httpx.Response(200,json={'schema':'sovereign-egress-v1','id':'a'*32,'payload':self.safe,'digest':hashlib.sha256(raw).hexdigest(),'cloud_sent':False})
    def provider(self,request):
        self.sent.append(request)
        return httpx.Response(200,json={'ok':True})
    def test_managed_catalog_and_route_only_accept_operator_metadata(self):
        import hmac
        from platform_endpoint import LEGACY_ENDPOINT
        cfg = Path(self.tmp.name) / 'connection.json'
        secret = '01' * 32
        cfg.write_text(json.dumps({'endpoint': LEGACY_ENDPOINT, 'secret': secret}))
        signature = hmac.new(bytes.fromhex(secret), b'test', hashlib.sha256).hexdigest()
        settings = {'endpoint': LEGACY_ENDPOINT, 'key': 'test.' + signature}
        route = {'mode':'manual', 'model_id':'fixture', 'complexity':'standard', 'difficulty':'standard',
                 'task_type':'general', 'allowed_pools':['general'], 'eligible_ids':['fixture']}
        original = httpx.Client
        def remote(req):
            self.sent.append(req)
            result = {'models':[{'id':'fixture'}]} if req.method == 'GET' else {'model_id':'fixture'}
            return httpx.Response(200, json=result)
        def client(**kwargs):
            return original(transport=httpx.MockTransport(remote), **kwargs)
        with patch.object(boundary._httpx, 'Client', side_effect=client), patch.dict(os.environ, {'PERSONAL_PLATFORM_ENDPOINT':LEGACY_ENDPOINT}):
            self.assertEqual(boundary.platform_metadata(cfg,settings,'/resolve',route), {'model_id':'fixture'})
            self.assertEqual([r.method for r in self.sent], ['GET','POST'])
            self.assertEqual(json.loads(self.sent[1].content), route)
            self.sent.clear()
            for path, change, value in [('/resolve',{},dict(route,messages=[])),('/resolve',{},dict(route,difficulty='text')),
                                        ('/models',{'endpoint':'https://other.invalid'},None),('/models',{'key':'wrong.sig'},None),
                                        ('/chat/completions',{},route),('/models?data=text',{},None)]:
                with self.assertRaises(ValueError):
                    boundary.platform_metadata(cfg,settings | change,path,value)
            self.assertEqual(self.sent, [])
            with self.assertRaises(ValueError):
                boundary.platform_metadata(cfg,settings,'/resolve',dict(route,model_id='private conversation'))
            self.assertEqual(len(self.sent),1)
            self.assertEqual(self.sent[0].method,'GET')
            self.assertNotIn(b'private conversation',self.sent[0].content)

    def test_sync_final_payload_and_headers_replaced(self):
        gateway=httpx.Client(transport=httpx.MockTransport(self.gateway))
        with patch.object(boundary._httpx,'Client',return_value=gateway):
            with privacy_http.Client(transport=httpx.MockTransport(self.provider)) as client:
                client.post(self.target,json=self.payload,headers={'authorization':'Bearer provider-secret','x-stainless-lang':'python'})
        self.assertEqual(json.loads(self.sent[0].content),self.safe)
        self.assertNotIn('x-stainless-lang',self.sent[0].headers)
        self.assertEqual(self.sent[0].headers['authorization'],'Bearer provider-secret')
    def test_unreviewed_transport_extensions_are_rejected(self):
        with privacy_http.Client(transport=httpx.MockTransport(self.provider)) as client:
            with self.assertRaisesRegex(RuntimeError, 'TRANSPORT_UNSUPPORTED'):
                client.post(self.target, json=self.payload, extensions={'trace': object()})
        self.assertEqual(self.sent, [])

    def test_private_identity_only_forwards_bearer_and_rejects_redirect(self):
        seen = []
        def redirect(request):
            seen.append(request)
            return httpx.Response(302, headers={'Location':'https://fixture.invalid/elsewhere'})
        target = 'http://synapse:8008/_matrix/client/v3/account/whoami'
        with patch.dict(os.environ, {'PERSONAL_AI_MATRIX':'http://synapse:8008'}):
            with privacy_http.Client(transport=httpx.MockTransport(redirect), follow_redirects=True) as client:
                with self.assertRaises(RuntimeError):
                    client.get(target, headers={'Authorization':'Bearer test','X-Private':'discard'})
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0].headers['Authorization'], 'Bearer test')
                self.assertNotIn('X-Private',seen[0].headers)
                for url in (target+'?q=x', target+'/more', target.replace('synapse','foreign.invalid')):
                    with self.assertRaises(RuntimeError):
                        client.get(url,headers={'Authorization':'Bearer test'})
                self.assertEqual(len(seen), 1)

    def test_own_number_read_only_forwards_bearer_to_the_fixed_node_service(self):
        seen = []
        def answer(request):
            seen.append(request)
            return httpx.Response(200, json={'number': '58213', 'changes': []})
        target = 'http://node-numbers-admin:8093/people/number'
        # The address is fixed in code; configuration cannot move it elsewhere.
        with patch.dict(os.environ, {'PERSONAL_NUMBER_URL': 'http://elsewhere.invalid:8093'}):
            self.assertEqual(boundary.number_url(), target)
        self.assertEqual(boundary.number_url(), target)
        with privacy_http.Client(transport=httpx.MockTransport(answer)) as client:
            client.get(target, headers={'Authorization': 'Bearer test', 'X-Private': 'discard'})
            self.assertEqual(seen[0].headers['Authorization'], 'Bearer test')
            self.assertNotIn('X-Private', seen[0].headers)
            for url in (target + '?address=other', target + '/more', target.replace('node-numbers-admin', 'foreign.invalid')):
                with self.assertRaises(RuntimeError):
                    client.get(url, headers={'Authorization': 'Bearer test'})
            with self.assertRaises(RuntimeError):
                client.post(target, json={'number': '1'}, headers={'Authorization': 'Bearer test'})
            with self.assertRaises(RuntimeError):
                client.get(target)
        self.assertEqual(len(seen), 1)

    def test_unapproved_never_reaches_provider(self):
        gateway=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(409,json={'error':'EGRESS_REVIEW_REQUIRED'})))
        with patch.object(boundary._httpx,'Client',return_value=gateway),privacy_http.Client(transport=httpx.MockTransport(self.provider)) as client:
            with self.assertRaisesRegex(RuntimeError,'REVIEW_REQUIRED'):client.post(self.target,json=self.payload)
        self.assertEqual(self.sent,[])
    def test_unknown_paths_queries_media_uploads_block_before_gateway(self):
        with privacy_http.Client(transport=httpx.MockTransport(self.provider)) as client:
            for url in ('https://provider.invalid/upload','https://provider.invalid/v1/chat/completions?private=value','http://127.0.0.1:9000/upload','https://provider.invalid:8443/v1/chat/completions','https://user:pass@provider.invalid/v1/chat/completions','https://provider.invalid/v1/chat/completions#private'):
                with self.assertRaises(RuntimeError):client.post(url,json=self.payload)
            with self.assertRaises(RuntimeError):client.post(self.target,files={'file':b'private'})
        self.assertEqual(self.sent,[])
    def test_duplicate_keys_and_compressed_payload_block(self):
        with privacy_http.Client(transport=httpx.MockTransport(self.provider)) as client:
            with self.assertRaises(RuntimeError):client.post(self.target,content=b'{"messages":[],"messages":[]}',headers={'content-type':'application/json'})
            with self.assertRaises(RuntimeError):client.post(self.target,json=self.payload,headers={'content-encoding':'gzip'})
    def test_sdk_transport_guard_after_mutating_hooks(self):
        async def run():
            async def hook(request):
                request._content=json.dumps(self.payload).encode();request.stream=httpx.ByteStream(request._content)
            gateway=httpx.AsyncClient(transport=httpx.MockTransport(self.gateway))
            with patch.object(boundary._httpx,'AsyncClient',return_value=gateway):
                original=privacy_http.AsyncClient.__bases__[0]
                async with original(transport=httpx.MockTransport(self.provider),event_hooks={'request':[hook]}) as client:
                    boundary.install_sdk_guard(client)
                    await client.post(self.target,json={'other':'before hook'})
        asyncio.run(run());self.assertEqual(json.loads(self.sent[0].content),self.safe)
    def test_thread_scope_not_inherited(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as pool:self.assertIsNone(pool.submit(boundary._scope.get).result())
    def test_invalid_receipt_never_dispatches(self):
        response=httpx.Response(200,json={'schema':'sovereign-egress-v1','payload':self.safe,'digest':'wrong','cloud_sent':False})
        with self.assertRaisesRegex(RuntimeError,'RECEIPT_INVALID'):boundary.rewrite(httpx.Request('POST',self.target),response)
    def test_redirect_cannot_forward_approved_payload(self):
        gateway=httpx.Client(transport=httpx.MockTransport(self.gateway))
        def redirect(request):
            self.sent.append(request)
            return httpx.Response(307,headers={'location':'https://unreviewed.invalid/upload'})
        with patch.object(boundary._httpx,'Client',return_value=gateway),privacy_http.Client(transport=httpx.MockTransport(redirect),follow_redirects=True) as client:
            with self.assertRaisesRegex(RuntimeError,'PATH_UNSUPPORTED'):client.post(self.target,json=self.payload)
        self.assertEqual(len(self.sent),1)
    def test_stream_entry_uses_same_final_guard(self):
        gateway=httpx.Client(transport=httpx.MockTransport(self.gateway))
        with patch.object(boundary._httpx,'Client',return_value=gateway),privacy_http.Client(transport=httpx.MockTransport(self.provider)) as client:
            with client.stream('POST',self.target,json=self.payload) as response:self.assertEqual(response.status_code,200)
        self.assertEqual(json.loads(self.sent[0].content),self.safe)
    def test_credential_and_account_binding_changes_scope(self):
        request=httpx.Request('POST',self.target,json=self.payload,headers={'authorization':'Bearer first'})
        first=boundary.envelope(request)['scope']
        request.headers['authorization']='Bearer second'
        self.assertNotEqual(boundary.envelope(request)['scope'],first)
        boundary.clear_scope()
        with self.assertRaisesRegex(RuntimeError,'SCOPE_REQUIRED'):boundary.envelope(request)

    def test_unknown_or_billing_headers_cannot_be_silently_removed(self):
        for name in ('x-private-note','openai-project','idempotency-key'):
            request=httpx.Request('POST',self.target,json=self.payload,headers={name:'sensitive-or-substantive'})
            with self.assertRaisesRegex(RuntimeError,'HEADERS_UNSUPPORTED'):boundary.envelope(request)
