# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-delegated execution only. No live accounts, models or repository writes."""
import unittest,sqlite3
from types import SimpleNamespace
from attachment_protocol import clean_content,vision_model
from guduu_personal.files import attachments
class Rejected(Exception):pass
class AttachmentsTests(unittest.TestCase):
 def test_no_external_images(self):
  with self.assertRaises(ValueError):clean_content([{'type':'text','text':'read'},{'type':'image_url','image_url':{'url':'https://example.com/a.jpg','detail':'low'}}],images_allowed=True)
 def test_image_not_in_history(self):
  with self.assertRaises(ValueError):clean_content([{'type':'text','text':'read'},{'type':'image_url','image_url':{'url':'data:image/jpeg;base64,/9j/2Q==','detail':'low'}}],images_allowed=False)
 def test_unknown_model_not_assumed_vision(self):
  self.assertFalse(vision_model('custom-unknown'))
  self.assertFalse(vision_model('example-chat'))
 def test_actor_and_thread_ownership(self):
  c=sqlite3.connect(':memory:');c.row_factory=sqlite3.Row;attachments.install(c)
  i='a'*32;c.execute('INSERT INTO attachments VALUES (?,?,?,?,?,?)',('alice',i,'private','',0,'ciphertext'))
  api=SimpleNamespace(Rejected=Rejected,unseal=lambda *args:{'id':i,'kind':'text','characters':1})
  with self.assertRaises(Rejected):attachments.selected(api,c,'bob','private',[i])
  with self.assertRaises(Rejected):attachments.selected(api,c,'alice','organization',[i])
  self.assertEqual(len(attachments.selected(api,c,'alice','private',[i])),1)
  c.execute('UPDATE attachments SET turn_id="sent"')
  with self.assertRaises(Rejected):attachments.selected(api,c,'alice','private',[i])
 def test_nine_attachments_allowed_tenth_rejected(self):
  c=sqlite3.connect(':memory:');c.row_factory=sqlite3.Row;attachments.install(c)
  ids=[format(i,'032x') for i in range(10)]
  for i in ids:c.execute('INSERT INTO attachments VALUES (?,?,?,?,?,?)',('alice',i,'private','',0,i))
  api=SimpleNamespace(Rejected=Rejected,unseal=lambda actor,key,doc:{'id':doc,'kind':'text','characters':1})
  self.assertEqual(len(attachments.selected(api,c,'alice','private',ids[:9])),9)
  with self.assertRaises(Rejected):attachments.selected(api,c,'alice','private',ids)
  with self.assertRaises(Rejected):attachments.selected(api,c,'alice','private',[ids[0]]*9)
 def test_nine_images_allowed_tenth_rejected(self):
  image={'type':'image_url','image_url':{'url':'data:image/jpeg;base64,/9j/2Q==','detail':'low'}}
  text={'type':'text','text':'compare'}
  self.assertEqual(len(clean_content([text]+[image]*9,images_allowed=True)),10)
  with self.assertRaises(ValueError):clean_content([text]+[image]*10,images_allowed=True)
class ParserIsolationTests(unittest.TestCase):
 WRAPPER = """import atexit, resource, runpy, sys, types
resource.setrlimit = lambda *a: None  # host rlimits are irrelevant to this contract
calls = []
fake = types.ModuleType('converter_sandbox')
def isolate(folder):
    calls.append(('isolate', folder))
    if folder == 'unavailable':
        raise RuntimeError('CONVERTER_ISOLATION_UNAVAILABLE')
fake.isolate = isolate
fake.deny_network = lambda: calls.append(('deny',))
sys.modules['converter_sandbox'] = fake
atexit.register(lambda: sys.stderr.write(repr(calls)))
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
 def run_parser(self,*mode):
  import subprocess,sys
  from pathlib import Path
  parser=str((Path(attachments.__file__).resolve().parents[2] / 'attachment_parser.py'))
  return subprocess.run([sys.executable,'-c',self.WRAPPER,parser,'text',*mode],input=b'hello',capture_output=True,timeout=30)
 def test_parser_child_isolates_before_reading_input(self):
  import json
  result=self.run_parser('--isolate','/work')
  self.assertEqual(json.loads(result.stdout)['text'],'hello')
  self.assertEqual(result.stderr.decode(),"[('isolate', '/work')]")
 def test_unavailable_isolation_keeps_previous_behavior_and_privacy_fails_closed_to_network_filter(self):
  import json
  result=self.run_parser('--isolate','unavailable')
  self.assertEqual((json.loads(result.stdout)['text'],result.stderr.decode()),('hello',"[('isolate', 'unavailable')]"))
  result=self.run_parser('--deny-network','--isolate','unavailable')
  self.assertEqual(result.stderr.decode(),"[('isolate', 'unavailable'), ('deny',)]")
  result=self.run_parser('--deny-network','--isolate','/work')
  self.assertEqual(result.stderr.decode(),"[('isolate', '/work')]")
 def test_linux_upload_passes_an_isolation_folder_to_the_parser(self):
  import base64,json
  from contextlib import contextmanager
  from unittest.mock import patch
  c=sqlite3.connect(':memory:');c.row_factory=sqlite3.Row
  @contextmanager
  def database():
   yield c
  api=SimpleNamespace(Rejected=Rejected,database=database,account=lambda c,a:{'revision':'r','thread':'t'},identify=lambda:'alice',
                      seal=lambda *a:'sealed',snapshot=lambda c,a:{'ok':True})
  seen=[]
  def run(command,**kw):
   seen.append(list(command));return SimpleNamespace(stdout=json.dumps({'kind':'text','text':'hello','characters':5}).encode())
  body={'action':'attachment_upload','revision':'r','thread':'t','id':'a'*32,'name':'note.txt','data':base64.b64encode(b'hello').decode()}
  with patch.object(attachments.platform,'system',return_value='Linux'),patch.object(attachments.subprocess,'run',side_effect=run):
   self.assertEqual(attachments.handle(api,'alice',body),{'ok':True})
  self.assertEqual(seen[0][-2],'--isolate')
  self.assertTrue(seen[0][-1].startswith(__import__('tempfile').gettempdir()))
if __name__=='__main__':unittest.main()
