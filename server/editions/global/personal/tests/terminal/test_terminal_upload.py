# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import tempfile
import unittest
from unittest.mock import patch
from test_draft_pr import API
from guduu_personal.terminal import terminal_upload as u

class UploadTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.api=API(self.tmp.name)
  self.target={'repository':'owner/repo','repository_id':12,'base':'main','commit':'a'*40}
  self.snapshot={'commit':'a'*40,'files':[{'path':'new.py','before_sha256':None,'content':'print(42)\n','mode':'100644'}]}
  for p in [patch.object(u,'target',return_value=('secret','/repos/owner/repo',self.target)),patch.object(u,'entries',return_value=('b'*40,[{'path':'new.py','mode':'100644','type':'blob','content':'print(42)\n'}])),patch.object(u.draft_pr,'write_permissions'),patch.object(u.github,'call',return_value=[])]:
   p.start();self.addCleanup(p.stop)
 def action(self,action,**fields):return u.handle(self.api,'actor',{'action':'terminal_upload_'+action,'revision':'r',**fields})['terminal_upload']
 def prepare(self):return self.action('prepare',snapshot=self.snapshot)['operation']['id']
 def test_preview_does_not_write(self):
  with patch.object(u.draft_pr,'write') as w:
   op=self.action('prepare',snapshot=self.snapshot)['operation'];w.assert_not_called();self.assertNotIn('snapshot',op)
 def test_confirm_creates_only_new_branch_once(self):
  key=self.prepare()
  with patch.object(u.draft_pr,'write',side_effect=[{'sha':'e'*40},{'sha':'c'*40},{'sha':'d'*40},{'object':{'sha':'d'*40}}]) as w:
   self.assertEqual(self.action('confirm',id=key)['operation']['state'],'completed')
   self.assertEqual([c.args[2] for c in w.call_args_list],['/git/blobs','/git/trees','/git/commits','/git/refs'])
   self.action('confirm',id=key);self.assertEqual(w.call_count,4)
 def test_unknown_never_replays_or_overwrites_receipt(self):
  key=self.prepare()
  with patch.object(u.draft_pr,'write',side_effect=u.github.Unavailable('unknown')) as w:
   self.assertEqual(self.action('confirm',id=key)['operation']['state'],'uncertain')
   self.action('confirm',id=key);self.action('prepare',snapshot=self.snapshot);self.action('check');self.assertEqual(w.call_count,1)
 def test_changed_connection_and_base_never_write(self):
  for field in ('connection','base'):
   self.api.a['github_connection']['revision']='connection';self.target['commit']='a'*40;key=self.prepare()
   if field=='connection':self.api.a['github_connection']['revision']='changed'
   else:self.target['commit']='b'*40
   with patch.object(u.draft_pr,'write') as w:self.assertIn('notice',self.action('confirm',id=key));w.assert_not_called()
 def test_reject_paths_duplicates_and_binary(self):
  for path in ('../x','a/.git/config','.env','.github/workflows/job.yml','private.key','a/../b','a//b'):
   bad=copy.deepcopy(self.snapshot);bad['files'][0]['path']=path
   with self.assertRaises(u.github.Unavailable):u.validate(bad)
  bad=copy.deepcopy(self.snapshot);bad['files']*=2
  with self.assertRaises(u.github.Unavailable):u.validate(bad)
  for content in ('x'*1000001,):
   bad=copy.deepcopy(self.snapshot);bad['files'][0]['content']=content
   with self.assertRaises(u.github.Unavailable):u.validate(bad)

class BaselineTests(unittest.TestCase):
 def test_add_file_and_reject_mismatched_existing(self):
  snap={'commit':'a'*40,'files':[{'path':'new.py','before_sha256':None,'content':'x','mode':'100644'}]}
  with patch.object(u.github,'call',side_effect=[{'tree':{'sha':'b'*40}},{'tree':[]}]):self.assertEqual(u.entries('token','/repos/owner/repo',snap)[1][0]['path'],'new.py')
  with patch.object(u.github,'call',side_effect=[{'tree':{'sha':'b'*40}},{'tree':[{'path':'new.py','type':'blob','mode':'100644','sha':'c'*40}]},{'encoding':'base64','content':'Y2hhbmdlZA=='}]):
   with self.assertRaises(u.github.Unavailable):u.entries('token','/repos/owner/repo',snap)

if __name__=='__main__':unittest.main()

class ExpandedSnapshotTests(unittest.TestCase):
 def test_binary_deletion_and_payload_bounds(self):
  binary={'path':'icon.png','before_sha256':None,'content':'AP8=','encoding':'base64','mode':'100644'}
  removed={'path':'old.py','before_sha256':'a'*64,'content':None,'encoding':'base64','mode':'100644'}
  value={'commit':'a'*40,'files':[binary,removed]}
  self.assertEqual(len(u.validate(value)['files']),2)
  for fields in ({'content':'???'},{'encoding':'unknown'},{'content':None}):
   bad=copy.deepcopy(value);bad['files'][0].update(fields)
   with self.assertRaises(u.github.Unavailable):u.validate(bad)
 def test_remote_binary_base_and_delete_tree(self):
  import hashlib
  snapshot={'commit':'a'*40,'files':[{'path':'old.bin','before_sha256':hashlib.sha256(b'\x00\xff').hexdigest(),'content':None,'mode':'100644'}]}
  with patch.object(u.github,'call',side_effect=[{'tree':{'sha':'b'*40}},{'tree':[{'path':'old.bin','type':'blob','mode':'100644','sha':'c'*40}]},{'encoding':'base64','content':'AP8='}]):
   self.assertIsNone(u.entries('token','/repos/owner/repo',snapshot)[1][0]['sha'])

class PullRequestTests(UploadTests):
 def complete(self):
  key=self.prepare()
  with patch.object(u.draft_pr,'write',side_effect=[{'sha':'e'*40},{'sha':'c'*40},{'sha':'d'*40},{'object':{'sha':'d'*40}}]):
   return self.action('confirm',id=key)['operation']
 def test_pr_reuses_existing_and_never_merges(self):
  op=self.complete();pr={'number':3,'head':{'ref':op['branch']},'base':{'ref':'main','repo':{'id':12}}}
  with patch.object(u.github,'call',side_effect=[{'object':{'sha':'d'*40}},[],{'object':{'sha':'d'*40}},[pr]]),patch.object(u.draft_pr,'write',return_value=pr) as write:
   self.assertTrue(self.action('pr',id=op['id'])['operation']['pr_url'].endswith('/pull/3'))
   self.action('pr',id=op['id']);self.assertEqual(write.call_count,1)
   self.assertTrue(write.call_args.args[3]['draft']);self.assertEqual(write.call_args.args[2],'/pulls')
 def test_changed_branch_never_creates_pr(self):
  op=self.complete()
  with patch.object(u.github,'call',return_value={'object':{'sha':'f'*40}}),patch.object(u.draft_pr,'write') as write:
   self.assertIn('notice',self.action('pr',id=op['id']));write.assert_not_called()


class UploadAdapterTests(UploadTests):
 def test_confirm_uses_real_write_adapter_for_all_objects(self):
  import httpx
  import json
  key=self.prepare();requests=[]
  def respond(request):
   requests.append(request)
   self.assertEqual(request.method,'POST')
   endpoint=request.url.path.removeprefix('/repos/owner/repo')
   payload=json.loads(request.content)
   if endpoint=='/git/blobs':
    self.assertEqual(payload,{'content':'print(42)\n','encoding':'utf-8'})
    value={'sha':'e'*40}
   elif endpoint=='/git/trees':
    self.assertEqual(payload['tree'][0]['sha'],'e'*40)
    self.assertNotIn('content',payload['tree'][0]);value={'sha':'c'*40}
   elif endpoint=='/git/commits':
    self.assertEqual(payload['parents'],['a'*40]);value={'sha':'d'*40}
   else:
    self.assertEqual(endpoint,'/git/refs')
    self.assertTrue(payload['ref'].startswith('refs/heads/guduu/terminal-'))
    value={'object':{'sha':'d'*40}}
   return httpx.Response(201,json=value)
  real_client=httpx.Client
  with patch.object(u.draft_pr.httpx,'Client',side_effect=lambda **kwargs:real_client(transport=httpx.MockTransport(respond),**kwargs)):
   self.assertEqual(self.action('confirm',id=key)['operation']['state'],'completed')
   self.action('confirm',id=key)
  self.assertEqual(len(requests),4)
 def test_write_adapter_rejects_ref_updates_and_merges(self):
  with patch.object(u.draft_pr.httpx,'Client') as client:
   for endpoint in ('/git/refs/heads/main','/pulls/1/merge','/contents/file.py','/git/blobs/anything'):
    with self.assertRaises(ValueError):u.draft_pr.write('token','/repos/owner/repo',endpoint,{})
   client.assert_not_called()

class TaskScopedUploadTests(PullRequestTests):
 def setUp(self):
  super().setUp()
  self.addCleanup(self.api.c.close)
  self.task='1'*32
  self.api.c.execute('CREATE TABLE personal_local_tasks (actor TEXT, task TEXT, document TEXT, PRIMARY KEY(actor,task))')
  self.api.c.executemany('INSERT INTO personal_local_tasks VALUES (?,?,?)',[('actor','1'*32,'{}'),('actor','2'*32,'{}')])
 def action(self,action,**fields):
  return super().action(action,task=self.task,**fields)
 def test_task_receipts_are_isolated_and_legacy_preserved(self):
  first=self.prepare();self.task='2'*32
  self.assertIsNone(self.action('base')['operation'])
  second=self.prepare();self.assertNotEqual(first,second)
  self.assertIsNone(super().action('base')['operation'])
  self.task='1'*32
  self.assertEqual(self.action('base')['operation']['id'],first)
 def test_other_actor_and_unknown_task_rejected_before_remote_calls(self):
  self.prepare()
  with patch.object(u,'target') as remote,patch.object(u.draft_pr,'write') as write:
   for actor,task in [('other',self.task),('actor','3'*32)]:
    with self.assertRaises(self.api.Rejected):
     u.handle(self.api,actor,{'action':'terminal_upload_base','revision':'r','task':task})
   remote.assert_not_called();write.assert_not_called()
 def test_explicit_missing_or_invalid_task_is_not_legacy(self):
  for task in [None,'',False,'../receipt','A'*32]:
   with self.assertRaises(self.api.Rejected):
    u.handle(self.api,'actor',{'action':'terminal_upload_base','revision':'r','task':task})
 def test_changed_account_revision_rejects_without_write(self):
  key=self.prepare();self.api.a['revision']='new'
  with patch.object(u.draft_pr,'write') as write:
   with self.assertRaises(self.api.Rejected):self.action('confirm',id=key)
   write.assert_not_called()
 def test_repository_or_base_branch_change_rejects_confirmation(self):
  for field,value in [('repository','owner/other'),('repository_id',13),('base','development')]:
   original=self.target[field];key=self.prepare();self.target[field]=value
   with patch.object(u.draft_pr,'write') as write:
    self.assertIn('notice',self.action('confirm',id=key));write.assert_not_called()
   self.target[field]=original
