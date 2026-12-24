# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Actual dispatcher with isolated accounts and a stub provider."""
import json
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.discovery import feed_interests as f
s=fixture.service
class InterestRouteTests(unittest.TestCase):
    setUp=fixture.Sessions.setUp
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    post=fixture.Sessions.post
    def test_freeform_dialogue_auto_shared_edit_and_account_isolation(self):
        state=self.state();self.assertEqual(state['feed_interest_discovery']['suggestions'],[])
        self.assertTrue(state['feed_interest_discovery']['enabled']);calls=[]
        async def generate(*args,**kw):
            calls.append(kw);return '可以一起研究。'+f.OPEN+json.dumps([dict(name='動畫角色一致性',reason='你表示長期關注',evidence='長期關注動畫角色一致性')],ensure_ascii=False)+f.CLOSE,{}
        with patch.object(s,'generate',generate):
            result=self.post('send',state,thread=state['thread'],id='a'*32,text='我長期關注動畫角色一致性',consent=True)
        self.assertEqual(result.status_code,200);state=self.state()
        self.assertEqual(len(calls),1);self.assertIn('NO predefined taxonomy',calls[0]['cooperation_prompt'])
        self.assertEqual(state['turns'][0]['reply'],'可以一起研究。')
        suggestion=state['feed_interest_discovery']['learned'][0]
        self.assertEqual(state['personalization']['personal'][0]['name'],'動畫角色一致性')
        self.assertTrue(state['personalization']['personal'][0]['feed'])
        self.assertEqual(self.state('two')['feed_interest_discovery']['suggestions'],[])
        accepted=self.post('interest_accept',state,id=suggestion['id'],name='我的動畫角色研究')
        self.assertEqual(accepted.status_code,200)
        self.assertEqual(accepted.get_json()['personalization']['personal'][0]['name'],'我的動畫角色研究')
        self.assertEqual(self.post('interest_accept',state,id=suggestion['id'],name='repeat').status_code,409)
    def test_off_never_asks_or_saves_metadata(self):
        state=self.post('interest_preferences',self.state(),enabled=False).get_json();calls=[]
        async def generate(*args,**kw):
            calls.append(kw);return '回答'+f.OPEN+'[]'+f.CLOSE,{}
        with patch.object(s,'generate',generate):
            result=self.post('send',state,thread=state['thread'],id='b'*32,text='hello',consent=True)
        self.assertEqual(result.status_code,200);self.assertNotIn('interest discovery',calls[0]['cooperation_prompt'])
        self.assertEqual(self.state()['feed_interest_discovery']['suggestions'],[])

    def test_topic_search_uses_current_account_and_selected_sources(self):
        from guduu_personal.discovery import interest_feed
        state=self.state()
        tags=[dict(id='c'*32,name='computer animation',enabled=True,feed=True)]
        state=self.post('personalization_save',state,section='personal',value=tags).get_json()
        with patch.object(interest_feed,'aggregate',return_value={'items':[],'status':'ready'}) as search:
            response=self.post('interest_feed',state,sources=['interest-social'])
            self.assertEqual(response.status_code,200)
            self.assertEqual(search.call_args.args[1],'one')
            self.assertEqual(search.call_args.args[2],['computer animation'])
            self.assertEqual(search.call_args.args[3],('interest-social',))
        with patch.object(interest_feed,'aggregate') as search:
            response=self.call(dict(action='interest_feed',revision='',sources=['interest-social']),actor='two')
            self.assertEqual(response.status_code,200);search.assert_not_called()
        self.assertEqual(self.post('interest_feed',state,sources=['http://localhost']).status_code,400)
    def test_removal_during_topic_search_discards_result(self):
        from guduu_personal.discovery import interest_feed; from guduu_personal.accounts import personalization
        state=self.state()
        state=self.post('personalization_save',state,section='personal',value=[dict(id='c'*32,name='animation',enabled=True,feed=True)]).get_json()
        def changed(*args):
            with s.database() as c:
                a=s.account(c,'one');personalization.update(a,'personal',[]);s.save(c,'one',a)
            return {'items':[{'title':'stale'}]}
        with patch.object(interest_feed,'aggregate',changed):
            response=self.post('interest_feed',state,sources=['interest-social']).get_json()
            self.assertEqual(response['interest_feed']['status'],'changed');self.assertEqual(response['interest_feed']['items'],[])
