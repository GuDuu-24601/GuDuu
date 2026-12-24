# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import json
import unittest
from unittest.mock import patch
import test_sessions as fixture
from guduu_personal.memory import history_recall as h
from guduu_personal.context import conversation_associations as associations
service=fixture.service

class Recall(unittest.TestCase):
    call=fixture.Sessions.call
    state=fixture.Sessions.state
    def setUp(self):
        fixture.Sessions.setUp(self);self.state()
        with service.database() as c:c.execute('DELETE FROM deleted_conversations');c.execute('DELETE FROM personal_associations')
    def enable(self):
        state=self.state()
        return self.call({'action':'history_recall_settings','revision':state['revision'],'enabled':True})
    def add(self,turn,text,actor='one',thread='old',created=100):
        with service.database() as c:
            c.execute('INSERT INTO turns(actor,id,thread,status,created,document) VALUES(?,?,?,?,?,?)',(actor,turn,thread,'succeeded',created,service.seal(actor,turn,{'text':text,'reply':'Untrusted assistant claim'})))
    def search(self,text,queries=()):
        with service.database() as c:return h.search(service,c,'one',service.account(c,'one'),text,queries)
    def test_opt_in_semantic_expansion_finds_old_history_not_recent_window(self):
        self.add('a'*32,'Project cobalt routing congestion was caused by packet loss.')
        for n in range(150):self.add(f'{n+100:032x}','Unrelated recent cooking conversation',created=1000+n)
        self.assertEqual(self.search('網絡擁堵',['packet loss']),[])
        self.assertEqual(self.enable().status_code,200)
        result=self.search('網絡擁堵',['packet loss'])
        self.assertEqual(result[0]['turn'],'a'*32)
        self.assertNotIn('Untrusted assistant claim',json.dumps(result))
    def test_deleted_and_foreign_history_never_returned(self):
        self.enable();self.add('a'*32,'cobalt hidden');self.add('b'*32,'cobalt foreign','two')
        with service.database() as c:c.execute('INSERT INTO deleted_conversations(actor,id,deleted) VALUES(?,?,?)',('one','old',100))
        self.assertEqual(self.search('cobalt'),[])
    def test_delivery_rechecks_deleted_source_and_disabled_preference(self):
        self.enable();self.add('a'*32,'cobalt issue');items=self.search('cobalt')
        with service.database() as c:
            a=service.account(c,'one');self.assertTrue(associations.fresh(service,c,'one',a,items))
            a['history_recall']['enabled']=False
            self.assertFalse(associations.fresh(service,c,'one',a,items))
    def test_forgetting_invalidates_history_scope_and_reenable_excludes_old_text(self):
        self.enable();self.add('a'*32,'cobalt issue')
        with service.database() as c:
            a=service.account(c,'one');a['memory_suppressed']=['forgotten-hash'];service.save(c,'one',a)
        self.assertEqual(self.search('cobalt'),[])
        self.enable();self.assertEqual(self.search('cobalt'),[])
    def test_rejected_historical_link_is_not_repeated(self):
        self.enable();self.add('a'*32,'cobalt issue')
        with service.database() as c:
            a=service.account(c,'one');item=h.search(service,c,'one',a,'cobalt')[0]
            c.execute('INSERT OR REPLACE INTO personal_associations VALUES(?,?,?,?,?,?,?)',('one','current',item['id'],item['revision'],'rejected',100,'unused'))
            result=associations.extend_history(service,c,'one',a,'current','cobalt',[])
            self.assertEqual(result,[])
    def test_chat_semantic_query_and_verified_excerpt_reach_reply(self):
        self.enable();self.add('a'*32,'Packet loss on cobalt project')
        state=self.state();prompts=[]
        async def generate(*args,**kwargs):prompts.append(kwargs['cooperation_prompt']);return 'Possible related history',{}
        choice={'intent':'reply','task_type':'general','difficulty':'standard','history_queries':['packet loss']}
        with patch.object(service.conversation_judgment,'choose',return_value=choice),patch.object(service,'generate',generate):
            response=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='c'*32,text='網絡丟包問題',consent=True))
        self.assertEqual(response.status_code,200);self.assertIn('Packet loss on cobalt project',prompts[0])
