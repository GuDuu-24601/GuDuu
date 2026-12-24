# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import os
import unittest
from unittest.mock import patch
import httpx
from guduu_personal.goals import goal_matrix_transport as transport


class GoalMatrixTests(unittest.TestCase):
    def test_exact_room_and_credential_scope(self):
        room = '!private:node'
        url = transport.BASE + '/_matrix/client/v3/rooms/%21private%3Anode/state'
        request = httpx.Request('GET', url, headers={'Authorization':'Bearer synthetic','x-extra':'strip'})
        self.assertIsNone(transport.protected(request))
        with patch.dict(os.environ, PERSONAL_AI_MATRIX=transport.BASE), transport.operation({'access_token':'synthetic'},room):
            self.assertNotIn('x-extra',transport.protected(request).headers)
            for altered in (httpx.Request('POST',url,headers=request.headers),
                            httpx.Request('GET',url+'?extra=1',headers=request.headers),
                            httpx.Request('GET',url.replace('private','other'),headers=request.headers),
                            httpx.Request('GET',url)):
                with self.assertRaises(RuntimeError):
                    transport.protected(altered)
        self.assertIsNone(transport.protected(request))

    def test_notice_bound_to_payload_and_environment(self):
        identity = {'access_token':'synthetic'}
        transaction = 'a'*64
        url = transport.BASE+'/_matrix/client/v3/rooms/%21private/send/m.room.message/goal-'+transaction
        def request(body):
            return httpx.Request('PUT',url,headers={'Authorization':'Bearer synthetic'},json=body)
        with transport.operation(identity,'!private',transaction=transaction,notice={'body':'update'}):
            with patch.dict(os.environ, PERSONAL_AI_MATRIX=transport.BASE):
                self.assertEqual(transport.protected(request({'body':'update'})).method,'PUT')
                with self.assertRaises(RuntimeError):transport.protected(request({'body':'changed'}))
            with patch.dict(os.environ, PERSONAL_AI_MATRIX='https://another'):
                with self.assertRaises(RuntimeError):transport.protected(request({'body':'update'}))

    def test_protected_http_client_checks_the_final_request(self):
        from guduu_personal.privacy import privacy_http
        from guduu_personal.privacy import privacy_boundary
        with patch.object(privacy_boundary,'required',return_value=True), patch.dict(os.environ,PERSONAL_AI_MATRIX=transport.BASE):
            def respond(request):
                self.assertEqual(request.headers['authorization'],'Bearer synthetic')
                self.assertNotIn('x-extra',request.headers)
                self.assertIn('timeout',request.extensions)
                return httpx.Response(200,json=[])
            with privacy_http.Client(transport=httpx.MockTransport(respond),headers={'Authorization':'Bearer synthetic','x-extra':'private'}) as client:
                url=transport.BASE+'/_matrix/client/v3/rooms/%21private/state'
                with transport.operation({'access_token':'synthetic'},'!private'):
                    self.assertEqual(client.get(url).status_code,200)
                with self.assertRaises(RuntimeError):
                    client.get(url)
