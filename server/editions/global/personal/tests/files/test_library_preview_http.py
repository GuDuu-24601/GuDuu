# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the authenticated route with encrypted retained data and no model calls."""
import base64, hashlib, unittest
import test_sessions as fixture

class PreviewHTTP(unittest.TestCase):
 def setUp(self):fixture.Sessions.setUp(self)
 def call(self,*args,**kwargs):return fixture.Sessions.call(self,*args,**kwargs)
 def test_owned_inactive_thread_download_preserves_account_and_rejects_other_actor(self):
  api=fixture.service
  state=self.call().get_json();thread='d'*32;turn='e'*32
  raw=b'# Retained markdown\n';file=dict(name='readme.md',content=raw.decode(),size=len(raw),digest=hashlib.sha256(raw).hexdigest())
  with api.database() as c:
   c.execute('INSERT INTO conversations VALUES (?,?,?,?,?)',('one',thread,1,1,api.seal('one','thread:'+thread,{'title':'Retained'})))
   c.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)',('one',turn,thread,'succeeded',1,api.seal('one',turn,{'generated_file':file})))
   before=dict(c.execute('SELECT * FROM accounts WHERE actor=?',('one',)).fetchone())
  body=dict(action='personal_library_file',revision=state['revision'],thread=thread,turn=turn,kind='files',index=0)
  response=self.call(body)
  self.assertEqual(response.status_code,200,response.get_json())
  self.assertEqual(base64.b64decode(response.get_json()['library_download']['content']),raw)
  with api.database() as c:self.assertEqual(dict(c.execute('SELECT * FROM accounts WHERE actor=?',('one',)).fetchone()),before)
  self.assertEqual(self.call(body,actor='two').status_code,404)
  with api.app.test_client() as client:
   self.assertEqual(client.post('/personal-ai/api/v1/chat',json=body,headers={'Origin':'https://foreign.invalid'}).status_code,403)
if __name__=='__main__':unittest.main()
