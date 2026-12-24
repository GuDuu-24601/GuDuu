# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch,MagicMock
from guduu_personal.goals import goal_operations as ops

class Operations(unittest.TestCase):
    def setUp(self):
        self.binding=patch.object(ops,'binding',return_value='scope');self.binding.start();self.addCleanup(self.binding.stop)
    def test_cloud_dispatch_then_readback_and_poll_never_dispatches(self):
        operation={'name':'cloud.command','arguments':{'workspace':'a'*32,'command':'pytest'},'acceptance':'exit_zero'}
        view={'commands':[{'id':'b'*32,'state':'succeeded','exit_code':0,'output':'ok'}]}
        with patch.object(ops.cloud_coding,'entitlement',return_value=999),patch.object(ops.cloud_coding,'rpc',return_value=view) as rpc:
            result=ops.run(None,'owner',operation,'b'*32,'scope')
            self.assertEqual(result['status'],'ready');self.assertEqual([c.args[0]['action'] for c in rpc.call_args_list],['command','status'])
            rpc.reset_mock();ops.run(None,'owner',operation,'b'*32,'scope',poll=True)
            self.assertEqual([c.args[0]['action'] for c in rpc.call_args_list],['status'])
            self.assertEqual(rpc.call_args.args[0]['owner'],'owner')
    def test_cloud_result_must_match_exact_job_and_exit_code(self):
        self.assertEqual(ops.cloud_result({'commands':[{'id':'other','state':'succeeded','exit_code':0}]},'job')['status'],'uncertain')
        self.assertEqual(ops.cloud_result({'commands':[{'id':'job','state':'succeeded','exit_code':1}]},'job')['status'],'uncertain')
        self.assertEqual(ops.cloud_result({'commands':[{'id':'job','state':'running'}]},'job')['status'],'pending')
    def test_connector_permission_error_is_not_empty_success(self):
        op={'name':'gmail.read','arguments':{},'acceptance':'read_ready'}
        with patch.object(ops.google_connection,'gmail_read',return_value={'status':'permission_required','items':[]}):
            self.assertEqual(ops.run(None,'owner',op,'request','scope')['status'],'permission_required')
    def test_connection_generation_is_rechecked_after_read(self):
        op={'name':'gmail.read','arguments':{},'acceptance':'read_ready'}
        with patch.object(ops,'binding',side_effect=['scope','changed']),patch.object(ops.google_connection,'gmail_read',return_value={'status':'ready','items':[]}):
            with self.assertRaisesRegex(ValueError,'CAPABILITY_CHANGED'):ops.run(None,'owner',op,'request','scope')
    def test_catalogue_rejects_unknown_writes_and_unbounded_arguments(self):
        self.assertFalse(ops.valid({'name':'gmail.send','arguments':{},'acceptance':'read_ready'}))
        self.assertFalse(ops.valid({'name':'cloud.command','arguments':{'workspace':'../x','command':'echo hi'},'acceptance':'exit_zero'}))
        self.assertFalse(ops.valid({'name':'notion.search','arguments':{'query':'x'*201},'acceptance':'read_ready'}))
        self.assertTrue(ops.valid({'name':'gmail.read','arguments':{},'acceptance':'review'}))

    def test_authorized_github_read_is_bound_to_repository_and_commit(self):
        app=MagicMock();app.account.return_value={};app.database.return_value.__enter__.return_value=None
        op={'name':'github.browse','arguments':{'repository':'owner/repo','path':'README.md'},'acceptance':'review'}
        with patch.object(ops.github_connection,'authorize',return_value=('token','/repos/owner/repo','c'*40)) as authorize,patch.object(ops.github_connection,'contents',return_value={'kind':'file','content':'Readme','partial':False}) as read:
            result=ops.run(app,'owner',op,'request','scope')
            self.assertEqual(result['commit'],'c'*40);self.assertEqual(result['status'],'ready')
            self.assertEqual(authorize.call_args.args[1],'owner/repo');self.assertEqual(read.call_args.args[-1],'README.md')
        self.assertFalse(ops.valid({**op,'arguments':{'repository':'owner/repo','path':'../secret'}}))
    def test_context7_read_is_exact_and_truncation_requires_review(self):
        from guduu_personal.connectors import mcp_connections
        app=MagicMock();app.account.return_value={'mcp_connections':{'context7':{'key':'fixture'}}}
        op={'name':'mcp.query','arguments':{'library':'/python/cpython','query':'asyncio locks'},'acceptance':'read_ready'}
        with patch.object(mcp_connections,'run',return_value={'text':'partial docs','truncated':True}) as read:
            result=ops.run(app,'owner',op,'request','scope')
            read.assert_called_once_with('fixture','/python/cpython','asyncio locks')
            self.assertTrue(result['partial']);self.assertEqual(result['status'],'ready')
