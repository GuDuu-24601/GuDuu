# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Authored offline MCP regressions; not run without validation delegation."""
import json
import unittest
from unittest.mock import patch
import httpx
from guduu_personal.connectors import mcp_connections as mcp


class Protocol(unittest.TestCase):
    def test_json_response_and_session(self):
        def handler(request):
            self.assertEqual(str(request.url),mcp.ENDPOINT)
            return httpx.Response(200,headers={'Mcp-Session-Id':'session'},json={'jsonrpc':'2.0','id':1,'result':{'ok':True}})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            headers={}
            self.assertEqual(mcp.rpc(client,'tools/list',{},headers,1),{'ok':True})
            self.assertEqual(headers['Mcp-Session-Id'],'session')

    def test_sse_ignores_notifications_and_matches_request(self):
        raw='data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\ndata: {"jsonrpc":"2.0","id":7,"result":{"content":[]}}\n\n'
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,headers={'Content-Type':'text/event-stream'},text=raw))) as client:
            self.assertEqual(mcp.rpc(client,'tools/call',{}, {},7),{'content':[]})

    def test_redirect_auth_error_and_wrong_id_fail_closed(self):
        responses=[httpx.Response(302,headers={'Location':'http://127.0.0.1'}),httpx.Response(401),httpx.Response(200,json={'jsonrpc':'2.0','id':9,'result':{}})]
        for response in responses:
            with self.subTest(response=response.status_code),httpx.Client(transport=httpx.MockTransport(lambda r:response)) as client:
                with self.assertRaises(mcp.Unavailable):mcp.rpc(client,'tools/list',{}, {},1)

    def test_malformed_envelope_and_boolean_id_are_rejected(self):
        for payload in [[], None, {'jsonrpc':'2.0','id':True,'result':{}}]:
            with self.subTest(payload=payload),httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=payload))) as client:
                with self.assertRaises((mcp.Unavailable,ValueError)):mcp.rpc(client,'tools/list',{}, {},1)

    def test_result_size_is_bounded(self):
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,content=b'x'*262145))) as client:
            with self.assertRaisesRegex(mcp.Unavailable,'MCP_RESULT_LIMIT'):mcp.rpc(client,'tools/list',{}, {},1)

    def test_projection_never_contains_credentials(self):
        account={'mcp_connections':{'context7':{'enabled':True,'key':'secret-key','tools':['query-docs']}}}
        self.assertNotIn('secret-key',json.dumps(mcp.projection(account)))
        self.assertEqual(mcp.projection({})['providers'][0]['status'],'disconnected')

    def test_only_explicit_command_forwards_query(self):
        account={'mcp_connections':{'context7':{'enabled':True,'key':'secret-key'}}}
        with patch.object(mcp,'run',return_value={'text':'docs'}) as call:
            for text in ['寫一個 React 頁面','他說 /docs react hooks','如果輸入 /docs react hooks 會怎樣']:
                self.assertIsNone(mcp.documentation(account,text))
            call.assert_not_called()
            self.assertEqual(mcp.documentation(account,'/docs /facebook/react hooks')['status'],'read')
            call.assert_called_once_with('secret-key','/facebook/react','hooks')

    def test_unconnected_never_calls_remote(self):
        with patch.object(mcp,'run') as call:
            self.assertEqual(mcp.documentation({},'/docs react hooks')['status'],'not_connected')
            call.assert_not_called()

    def test_only_documentation_tools_are_exposed(self):
        calls=[]
        def rpc(client,method,params,headers,identity=None):
            calls.append((method,params))
            if method=='initialize':return {'protocolVersion':'2025-03-26'}
            if method=='tools/list':return {'tools':[{'name':n} for n in ['query-docs','resolve-library-id','delete_all']]}
            if method=='tools/call':return {'content':[{'type':'text','text':'result secret-key'}]}
        with patch.object(mcp,'rpc',side_effect=rpc):
            self.assertEqual(mcp.run('secret-key')['tools'],['query-docs','resolve-library-id'])
            result=mcp.run('secret-key','/facebook/react','hooks')
            self.assertNotIn('secret-key',result['text'])
            self.assertEqual(calls[-1][1]['name'],'query-docs')


if __name__=='__main__':unittest.main()
