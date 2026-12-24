# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from unittest.mock import patch,MagicMock
from guduu_personal.catalog import skill_discovery as discovery

class AcquisitionSafety(unittest.TestCase):
 def test_disabled_skill_is_not_an_available_selector_choice(self):
  client=MagicMock();response=client.__enter__.return_value.post.return_value
  response.status_code=200;response.content=b'{}'
  response.json.return_value={'choices':[{'finish_reason':'stop','message':{'content':'{"id":"disabled","search":null}'}}]}
  with patch.object(discovery.skills,'catalog',return_value=[dict(id='disabled',name='Private disabled skill',description='Reports',enabled=False,missing=[])]),patch.object(discovery.httpx,'Client',return_value=client):
   with self.assertRaises(discovery.Unavailable):discovery.choose(dict(endpoint='https://example.invalid',model='test',key='not-a-secret'),'Make a report',{},only=True)

 def test_fenced_json_is_parsed_without_retry(self):
  client=MagicMock();response=client.__enter__.return_value.post.return_value
  response.status_code=200;response.content=b'{}'
  response.json.return_value={'choices':[{'finish_reason':'stop','message':{'content':'```json\n{"id":null,"search":"github"}\n```'}}]}
  with patch.object(discovery.httpx,'Client',return_value=client):
   self.assertEqual(discovery.choose(dict(endpoint='https://example.invalid',model='test',key='not-a-secret'),'Find an issue skill',{},only=True),{'id':None,'search':'github'})
  self.assertEqual(client.__enter__.return_value.post.call_count,1)

 def test_auto_install_does_not_revive_disabled_existing_skill(self):
  service=MagicMock();service.identify.return_value='owner'
  service.account.return_value={'revision':'r','github_skills':[{'id':'s','enabled':False}]};service.run_cancelled.return_value=False
  with patch.object(discovery,'package',return_value={'id':'s'}):
   with self.assertRaises(discovery.Unavailable):discovery.install(service,'owner',{'id':'s'},'r','turn')
  service.save.assert_not_called()

 def test_identity_change_aborts_before_private_write(self):
  service=MagicMock();service.identify.return_value='different-owner';service.Rejected=RuntimeError
  with patch.object(discovery,'package',return_value={'id':'s'}):
   with self.assertRaises(RuntimeError):discovery.install(service,'owner',{'id':'s'},'r','turn')
  service.database.assert_not_called();service.save.assert_not_called()

if __name__=='__main__':unittest.main()
