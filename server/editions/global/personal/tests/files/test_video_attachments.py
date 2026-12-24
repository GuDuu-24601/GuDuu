# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest,struct,base64,json,subprocess,sys
from pathlib import Path
from video_attachment import inspect,read
from attachment_protocol import clean_content,has_video,video_model
from task_routing import select_model,classify_task

def box(k,v): return struct.pack('>I4s',len(v)+8,k)+v

def sample(seconds=2,kind=b'vide'):
 return box(b'ftyp',b'isom'+b'\0'*4+b'mp42')+box(b'moov',box(b'mvhd',b'\0'*12+struct.pack('>II',1000,seconds*1000))+box(b'trak',box(b'mdia',box(b'hdlr',b'\0'*8+kind))))+box(b'mdat',b'\0'*8)

class MediaTests(unittest.TestCase):
 def test_video_metadata_no_payload_in_context(self):
  from guduu_personal.files import attachments
  doc=read(sample());doc.update(name='clip.mp4',id='a'*32,size=120,digest='b')
  self.assertEqual(doc['duration_seconds'],2);self.assertFalse(doc['has_audio'])
  self.assertNotIn('video',attachments.context([doc])[0])
 def test_malformed_and_audio_only_rejected(self):
  for raw in [b'',b'fake.mp4',sample()[:-1],sample(kind=b'soun'),sample(61)]:
   with self.subTest(raw=raw[:4]),self.assertRaises(ValueError):inspect(raw)
 def test_nine_mixed_wire_and_tenth_rejected(self):
  video={'type':'image_url','image_url':{'url':read(sample())['video'],'detail':'low'}}
  content=[{'type':'text','text':'Summarize the clips'}]+[video]*9
  self.assertTrue(has_video(clean_content(content,images_allowed=True)))
  with self.assertRaises(ValueError):clean_content(content+[video],images_allowed=True)
  with self.assertRaises(ValueError):clean_content(content,images_allowed=False)
 def test_external_url_and_mime_spoof_rejected(self):
  for url in ['https://example.com/a.mp4','data:video/quicktime;base64,'+base64.b64encode(sample()).decode()]:
   with self.assertRaises(ValueError):clean_content([{'type':'text','text':'x'},{'type':'image_url','image_url':{'url':url,'detail':'low'}}],images_allowed=True)
 def test_auto_routes_only_eligible_video_models(self):
  rows=[{'id':'text','model':'gpt-6-sol'},{'id':'video','model':'google/gemini-4-hydrogen'}]
  config={'model_id':'text'}
  args=dict(mode='auto',model_id='',complexity='complex',task_type='video',allowed_pools=['general'])
  self.assertEqual(select_model(config,rows,**args)[0]['id'],'video')
  with self.assertRaises(LookupError):select_model(config,rows,eligible_ids=['text'],**args)
  with self.assertRaises(LookupError):select_model(config,rows[:1],**args)
  with self.assertRaises(LookupError):select_model(config,rows,mode='manual',model_id='text',complexity='complex',task_type='video')
 def test_classification_and_capability(self):
  self.assertEqual(classify_task('write a summary',has_video=True),'video')
  self.assertTrue(video_model('google/gemini-4-hydrogen'))
  self.assertFalse(video_model('google/gemini-3.1-flash-image'))
  self.assertFalse(video_model('claude-sonnet-5-5'))
 def test_upload_nine_then_tenth_keeps_owner_scope(self):
  from guduu_personal.files import attachments; import sqlite3; import contextlib
  from types import SimpleNamespace
  from unittest.mock import patch
  c=sqlite3.connect(':memory:');c.row_factory=sqlite3.Row
  @contextlib.contextmanager
  def database():
   with c:yield c
  api=SimpleNamespace(Rejected=ValueError,database=database,account=lambda c,a:{'revision':1,'thread':'b'*32},identify=lambda:'alice',seal=lambda a,k,d:json.dumps(d),unseal=lambda a,k,d:json.loads(d),snapshot=lambda c,a:{'files':attachments.drafts(api,c,a,'b'*32)})
  # Parser execution is separately tested with a real clip; this test isolates storage/admission.
  with patch.object(attachments.subprocess,'run',return_value=SimpleNamespace(stdout=b'{"kind":"text","text":"x","characters":1}')):
   for i in range(9):
    v=attachments.handle(api,'alice',{'action':'attachment_upload','revision':1,'thread':'b'*32,'id':format(i,'032x'),'name':'test.txt','data':'eA=='})
    self.assertEqual(len(v['files']),i+1)
   with self.assertRaises(ValueError):attachments.handle(api,'alice',{'action':'attachment_upload','revision':1,'thread':'b'*32,'id':'f'*32,'name':'test.txt','data':'eA=='})
  self.assertEqual(len(attachments.drafts(api,c,'alice','b'*32)),9)
  self.assertEqual(attachments.drafts(api,c,'bob','b'*32),[])
 def test_real_clip(self):
  path=Path(__file__).with_name('test-clip.mp4')
  self.assertTrue(path.exists(), 'The generated audio/video fixture must be present')
  meta=inspect(path.read_bytes());self.assertTrue(meta['has_audio']);self.assertGreater(meta['duration_seconds'],1)
if __name__=='__main__':unittest.main()
