# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from guduu_personal.connectors import github_connection as github

class OperatorConfiguration(unittest.TestCase):
    def test_private_config_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'github.json'
            path.write_text(json.dumps({'enabled':True,'client_id':'example-client-123','app_slug':'example-app'}))
            path.chmod(0o600)
            with patch.dict('os.environ',{'PERSONAL_GITHUB_CONFIG':str(path)},clear=True):
                self.assertEqual(github.client_id(),'example-client-123')
                self.assertEqual(github.projection({})['installation_url'],'https://github.com/apps/example-app')
                with patch.dict('os.environ',{'PERSONAL_GITHUB_CLIENT_ID':'override-client-123'}):
                    self.assertEqual(github.client_id(),'override-client-123')
                path.chmod(0o644)
                self.assertEqual(github.client_id(),'')
                path.chmod(0o600)
                path.write_text('{bad')
                self.assertEqual(github.client_id(),'')

class SharedAppSlug(unittest.TestCase):
    def test_configured_slug_is_used_by_projection_listing_and_draft_permissions(self):
        from guduu_personal.terminal import draft_pr
        def call(method, path, **kwargs):
            if path=='/user/installations?per_page=100':
                return {'installations':[{'id':5,'app_slug':'example-app','permissions':{'contents':'write','pull_requests':'write'}}]}
            if path.startswith('/user/installations/5/repositories'):
                return {'total_count':1,'repositories':[{'full_name':'owner/repo','private':True}]}
            if path=='/repos/owner/repo':return {'permissions':{'push':True}}
            raise AssertionError(path)
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'github.json'
            path.write_text(json.dumps({'enabled':True,'client_id':'example-client-123','app_slug':'example-app'}))
            path.chmod(0o600)
            with patch.dict('os.environ',{'PERSONAL_GITHUB_CONFIG':str(path)},clear=True), \
                    patch.object(github,'token',return_value='token'), patch.object(github,'call',side_effect=call):
                self.assertEqual(github.app_slug(),'example-app')
                self.assertEqual(github.repositories({})[0],[{'name':'owner/repo','private':True}])
                draft_pr.write_permissions({},'owner/repo')
                with patch.dict('os.environ',{'PERSONAL_GITHUB_APP_SLUG':'other-app'}):
                    self.assertEqual(github.repositories({})[0],[])
                    self.assertEqual(github.projection({})['installation_url'],'https://github.com/apps/other-app')

class BoundedRepositoryRead(unittest.TestCase):
    def test_explicit_file_skips_recursive_tree_and_keeps_authorization(self):
        def response(method, path, **kwargs):
            self.assertIn('/git/commits/', path)
            return {'tree': {'sha': 'b'*40}}
        with patch.object(github,'authorize',return_value=('token','/repos/org/repo','a'*40)) as auth, patch.object(github,'call',side_effect=response) as call, patch.object(github,'contents',return_value={'kind':'file','content':'readme','partial':False}) as content:
            result=github.read({},('org','repo'),'讀取 https://github.com/org/repo 的 README.md')
            self.assertEqual(result['files'][0]['path'],'README.md')
            self.assertEqual(auth.call_count,2)
            self.assertEqual(call.call_count,1)
            self.assertEqual(content.call_args.args[-1],'README.md')

    def test_oversize_tree_falls_back_to_bounded_inventory(self):
        calls=[]
        def response(method,path,**kwargs):
            calls.append(path)
            if '/git/commits/' in path:return {'tree':{'sha':'b'*40}}
            if '?recursive=1' in path:raise github.ResponseTooLarge('large')
            return {'tree':[{'path':'README.md','type':'blob','mode':'100644','size':6},{'path':'nested','type':'tree','sha':'b'*40}]}
        with patch.object(github,'authorize',return_value=('token','/repos/org/repo','a'*40)), patch.object(github,'call',side_effect=response), patch.object(github,'contents',return_value={'kind':'file','content':'readme','partial':False}):
            result=github.read({},('org','repo'),'介紹這個倉庫')
            self.assertEqual(len(calls),14)
            self.assertTrue(result['truncated'])
            self.assertEqual(result['files'][0]['path'],'README.md')

    def test_context_budget_preserves_source_and_marks_truncation(self):
        original={'files':[{'path':'test.py','content':'中'*30000,'url':'https://github.com/org/repo/blob/'+'a'*40+'/test.py'}],'truncated':False}
        result=github.bounded_context(original)
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=False)),8000)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['files'][0]['url'],original['files'][0]['url'])
        self.assertEqual(len(original['files'][0]['content']),30000)

    def test_ci_annotations_follow_exact_run_job(self):
        def response(method,path,**kwargs):
            if path.endswith('/actions/runs/17'):return {'repository':{'full_name':'org/repo'},'head_sha':'a'*40}
            if '/jobs?' in path:return {'total_count':1,'jobs':[{'name':'check','check_run_url':'https://api.github.com/repos/org/repo/check-runs/99','steps':[]}]}
            if path.endswith('/check-runs/99'):return {'id':99,'name':'check','conclusion':'failure'}
            if '/annotations?' in path:return [{'message':'Missing screenshots'}]
            self.fail('Unexpected endpoint: '+path)
        with patch.object(github,'authorize'),patch.object(github,'call',side_effect=response):
            result=github.diagnostics({},'org/repo','token','/repos/org/repo',run_id='17')
            self.assertEqual(result['diagnostics']['checks'][0]['annotations'][0]['message'],'Missing screenshots')

if __name__=='__main__':unittest.main()
