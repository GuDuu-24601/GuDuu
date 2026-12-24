# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline retained preview scope, identity and corruption checks."""
import base64, hashlib, json, unittest
from guduu_personal.files import library_preview
from test_personal_library import Library

class Preview(Library):
 def setUp(self):
  super().setUp()
  self.c.execute('CREATE TABLE attachments(actor,id,thread,turn_id,document)')
 def file(self,data=b'hello'):
  return dict(name='note.md',content=base64.b64encode(data).decode(),encoding='base64',size=len(data),digest=hashlib.sha256(data).hexdigest())
 def preview(self,actor='owner',**changes):
  body=dict(action='personal_library_file',revision='unused',thread=self.thread,turn=f'{1:032x}',kind='files',index=0);body.update(changes)
  return library_preview.read(self.app,actor,body)['library_download']
 def test_no_selected_chat_or_snapshot_required(self):
  self.add(1,'sample',generated_file=self.file())
  self.assertEqual(base64.b64decode(self.preview()['content']),b'hello')
 def test_duplicate_names_use_position_and_failed_bundle_excluded(self):
  self.add(1,'sample',generated_file=self.file(),file_bundle=[dict(state='failed',generated_file=self.file(b'bad')),dict(state='succeeded',generated_file=self.file(b'second'))])
  self.assertEqual(base64.b64decode(self.preview(index=1)['content']),b'second')
  with self.assertRaises(ValueError):self.preview(index=2)
 def test_scope_deleted_failed_and_identity(self):
  self.add(1,'sample',generated_file=self.file())
  for changes in ({'actor':'other'},{'thread':'b'*32},{'turn':'c'*32}):
   with self.assertRaises(ValueError):self.preview(**changes)
  self.app.identify=lambda:'other'
  with self.assertRaises(ValueError):self.preview()
  self.app.identify=lambda:'owner'
  self.c.execute('UPDATE turns SET status="uncertain"')
  with self.assertRaises(ValueError):self.preview()
  self.c.execute('UPDATE turns SET status="succeeded"')
  self.c.execute('DELETE FROM conversations WHERE actor="owner"')
  with self.assertRaises(ValueError):self.preview()
 def test_corruption_and_schema(self):
  item=self.file();item['content']='d3Jvbmc=';self.add(1,'sample',generated_file=item)
  with self.assertRaises(ValueError):self.preview()
  for value in (True,-1,9,'0',0.5):
   with self.assertRaises(ValueError):self.preview(index=value)
  with self.assertRaises(ValueError):self.preview(extra=True)
 def upload(self,legacy=False):
  item=self.file();item.pop('content');item.pop('encoding');item['id']='b'*32
  self.add(1,'sample',status='uncertain',attachments=[item])
  doc=dict(item,text='retained text') if legacy else dict(item,original=base64.b64encode(b'hello').decode())
  self.c.execute('INSERT INTO attachments VALUES (?,?,?,?,?)',('owner',item['id'],self.thread,f'{1:032x}',json.dumps(['owner','attachment:'+item['id'],doc])))
 def test_upload_original_and_draft_not_readable(self):
  self.upload();self.assertEqual(base64.b64decode(self.preview(kind='uploads')['content']),b'hello')
  self.c.execute('UPDATE attachments SET turn_id=""')
  with self.assertRaises(ValueError):self.preview(kind='uploads')
 def test_legacy_and_all_nine_uploads(self):
  self.upload(True);result=self.preview(kind='uploads')
  self.assertEqual((result['name'],result['rendition']),('note.md.txt','extracted_text'))
  self.assertEqual(len(library_preview.entries({'attachments':[{'name':str(i)} for i in range(9)]},'uncertain')[1]),9)
if __name__=='__main__':unittest.main()
