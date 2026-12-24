# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Private conversation must use live owner-scoped facts, not model guesses."""
import copy
import json
import time
import unittest
from unittest.mock import patch
import httpx
from guduu_personal.connectors import github_connection as github
from guduu_personal.context import conversation_judgment as judgment


class ConnectionFacts(unittest.TestCase):
    def account(self):
        return {'github_connection': {'token': 'secret-token', 'expires': time.time()+600,
                'revision': 'one', 'login': 'owner', 'selected': 'org/repo',
                'pending': {'user_code': 'SECRET-CODE', 'device_code': 'secret-device',
                            'expires': time.time()+60, 'interval': 5}}}

    def test_plain_dialogue_has_safe_status_without_network(self):
        account=self.account();before=copy.deepcopy(account)
        with patch.object(github,'repositories') as read:
            result=github.conversation_context(account)
        read.assert_not_called()
        self.assertEqual(result, {'configured':bool(github.client_id()), 'status':'connected',
            'login':'owner','selected':'org/repo','inventory_status':'not_checked'})
        self.assertEqual(account,before)
        self.assertNotIn('secret',json.dumps(result).lower())
        self.assertNotIn('code',json.dumps(result).lower())

    def test_inspection_uses_current_owner_and_preserves_partial(self):
        account=self.account()
        with patch.object(github,'repositories',return_value=([{'name':'org/repo','private':True}],True)) as read:
            result=github.conversation_context(account,inspect=True)
        read.assert_called_once_with(account,max_pages=2)
        self.assertTrue(result['partial'])
        self.assertEqual(result['inventory_status'],'checked')
        self.assertEqual(result['repositories'][0]['name'],'org/repo')
        self.assertEqual(github.conversation_context({})['status'],'disconnected')

    def test_unavailable_is_not_empty_or_disconnected(self):
        with patch.object(github,'repositories',side_effect=github.Unavailable('private failure')):
            result=github.conversation_context(self.account(),inspect=True)
        self.assertEqual(result['status'],'connected')
        self.assertEqual(result['inventory_status'],'unavailable')
        self.assertNotIn('repositories',result)
        self.assertNotIn('private failure',str(result))

    def test_empty_inventory_is_successfully_checked(self):
        with patch.object(github,'repositories',return_value=([],False)):
            result=github.conversation_context(self.account(),inspect=True)
        self.assertEqual(result['repositories'],[])
        self.assertEqual(result['inventory_status'],'checked')

    def test_expired_and_disconnected_never_use_credentials(self):
        account=self.account();account['github_connection']['expires']=0
        with patch.object(github,'repositories') as read:
            self.assertEqual(github.conversation_context(account,inspect=True)['status'],'expired')
            self.assertEqual(github.conversation_context({},inspect=True)['status'],'disconnected')
        read.assert_not_called()

    def test_inventory_and_prompt_are_bounded(self):
        with patch.object(github,'repositories',return_value=([{'name':f'org/r{i}','private':False} for i in range(200)],False)):
            result=github.conversation_context(self.account(),inspect=True)
        self.assertEqual(len(result['repositories']),100)
        self.assertTrue(result['partial'])
        calls=[]
        def response(method,path,**kwargs):
            calls.append(path)
            if '/user/installations?' in path:
                return {'total_count':1,'installations':[{'id':1,'app_slug':'test-app'}]}
            return {'total_count':500,'repositories':[{'full_name':f'org/r{len(calls)}','private':True}]}
        with patch.dict('os.environ',{'PERSONAL_GITHUB_APP_SLUG':'test-app'}),patch.object(github,'call',side_effect=response):
            rows,partial=github.repositories(self.account(),max_pages=2)
        self.assertEqual(len(calls),3)
        self.assertEqual(len(rows),2)
        self.assertTrue(partial)

    def test_revoke_reconnect_and_expiry_invalidate_inflight_facts(self):
        account=self.account();before=github.conversation_binding(account)
        account['github_connection']['revision']='two'
        self.assertNotEqual(before,github.conversation_binding(account))
        account['github_connection']['revision']='one'
        account['github_connection']['expires']=0
        self.assertNotEqual(before,github.conversation_binding(account))
        self.assertNotEqual(before,github.conversation_binding({}))


class SemanticConnectionIntent(unittest.TestCase):
    def response(self, intent):
        value={'intent':intent,'task_type':'general','difficulty':'standard'}
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]})

    def test_followup_goes_through_model_with_context(self):
        history=[{'role':'user','content':'我剛連接了 GitHub'},{'role':'assistant','content':'好的'}]
        with patch.object(judgment.usage_transport,'post',return_value=self.response('github_connection')) as post:
            result=judgment.choose({},'那現在能看到哪些？',history)
        self.assertEqual(result['intent'],'github_connection')
        payload=json.loads(post.call_args.kwargs['messages'][1]['content'])
        self.assertEqual(payload['history'],history)
        self.assertEqual(payload['latest'],'那現在能看到哪些？')

    def test_shared_channel_cannot_select_private_inventory(self):
        with patch.object(judgment.usage_transport,'post',return_value=self.response('github_connection')):
            self.assertEqual(judgment.choose({},'能看到什麼倉庫',[],channel=True),judgment.fallback())

    def test_failed_judge_does_not_guess_or_grant_tool(self):
        with patch.object(judgment.usage_transport,'post',side_effect=ValueError()):
            self.assertIsNone(judgment.choose({},'GitHub連接',[]))
        self.assertFalse(judgment.valid({'intent':'github_connection','task_type':'general','difficulty':'standard','token':'secret'}))


if __name__=='__main__':unittest.main()
