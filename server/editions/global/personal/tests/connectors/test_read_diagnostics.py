# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the guarded HTTP boundary without a real socket or credential."""
import json
import unittest
from unittest.mock import patch
import httpx
from guduu_personal.connectors import github_connection as github, read_diagnostics as diagnostics
from guduu_personal.goals import resident_tasks as tasks


class ReadDiagnostics(unittest.TestCase):
    def run_case(self, replies):
        self.sent=[]
        def handler(transport, request):
            self.sent.append(request.extensions['timeout'])
            value=replies.pop(0)
            if isinstance(value,Exception):raise value
            if isinstance(value,dict):return httpx.Response(200,json=value)
            return value
        def read():
            items,partial=github.repositories({},max_pages=1)
            work={'data':{'operation':{'name':'github.repositories'}}}
            return tasks.reduce_read(work,dict(status='ready',items=items,partial=partial))
        with patch.object(httpx.HTTPTransport,'handle_request',handler), \
                patch.object(github,'token',return_value='secret-do-not-copy'), \
                patch.object(github,'app_slug',return_value='fixture'):
            result=diagnostics.bounded(('one','run'),read)
        self.assertNotIn('secret',json.dumps(result))
        self.assertNotIn('private',json.dumps(result))
        self.assertIsNone(diagnostics.current())
        return result

    def test_http_failures(self):
        for status,reason in [(401,'connection'),(403,'access_denied'),(429,'rate_limit'),(503,'upstream')]:
            with self.subTest(status=status):
                result=self.run_case([httpx.Response(status,text='secret')])
                self.assertEqual(result['reason'],reason)
                self.assertEqual(result['diagnostic']['http'],status)
                self.assertEqual(result['diagnostic']['stage'],'installations')
                self.assertEqual(len(self.sent),1)
        self.assertEqual(self.run_case([httpx.Response(403,headers={'X-RateLimit-Remaining':'0'})])['reason'],'rate_limit')

    def test_transport_failures(self):
        for error,reason in [(httpx.ConnectTimeout,'connect_timeout'),(httpx.ReadTimeout,'read_timeout'),
                             (httpx.ConnectError,'network')]:
            with self.subTest(reason=reason):
                result=self.run_case([error('secret')])
                self.assertEqual(result['reason'],reason)
                self.assertEqual(result['diagnostic']['http'],0)
                self.assertEqual(result['diagnostic']['requests'],1)

    def test_response_validation(self):
        first=dict(total_count=1,installations=[dict(id=1,app_slug='fixture')])
        result=self.run_case([first,dict(total_count=1,repositories=[{'full_name':'private/name'}])])
        self.assertEqual(result['count'],1)
        self.assertEqual(result['diagnostic']['stage'],'repositories')
        self.assertEqual(result['diagnostic']['requests'],2)
        self.assertEqual(self.sent[0]['connect'],5.)
        result=self.run_case([first,httpx.Response(502)])
        self.assertEqual(result['diagnostic']['stage'],'repositories')
        self.assertEqual(result['reason'],'upstream')
        for value in ({},dict(total_count=1,repositories=[]),dict(total_count=1,repositories=[{}])):
            self.assertEqual(self.run_case([first,value])['reason'],'incomplete')
        self.assertEqual(self.run_case([httpx.Response(200,text='secret')])['reason'],'invalid_response')
        self.assertEqual(self.run_case([httpx.Response(200,content=b'x'*2000001)])['reason'],'oversize')

    def test_zero_is_verified_only_from_complete_page(self):
        self.assertEqual(self.run_case([dict(total_count=0,installations=[])])['count'],0)
        self.assertNotIn('count',self.run_case([dict(installations=[])]))
