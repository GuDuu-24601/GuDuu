# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import copy
import json
import sqlite3
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
from guduu_personal.memory import memory
from guduu_personal.memory import room_memory as subject

class Rejected(Exception):
    def __init__(self, code, status=400): self.code, self.status = code, status

class RoomMemoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:'); self.db.row_factory = sqlite3.Row
        self.accounts = {'alice':{'enabled':True,'revision':'r','memories':[]},'bob':{'enabled':True,'revision':'b'}}
        @contextmanager
        def database():
            with self.db: yield self.db
        def save(c, actor, value): self.accounts[actor] = copy.deepcopy(value)
        def settings(actor, value, request_id, *, task, purpose, text):
            self.assertEqual(purpose,'memory'); self.assertEqual(task,request_id)
            return {'_optional_dispatch': ('room_memory',), '_meter':object(), 'model':'existing-model'}
        self.app = SimpleNamespace(Rejected=Rejected, database=database, account=lambda c,a:copy.deepcopy(self.accounts[a]),
            save=save, model_settings=Mock(side_effect=settings), memory_capacity=lambda a:100,
            request=SimpleNamespace(headers={'Authorization':'Bearer fixture'}))
        self.auth = patch.object(subject,'authorize',return_value=('audience','I prefer concise replies.')).start()
        patch.object(subject.httpx,'Client').start()
        self.response = SimpleNamespace(status_code=200,content=b'{}',json=lambda:{'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'memories':['I prefer concise replies.']})}}]})
        self.post = patch.object(subject,'post',return_value=self.response).start()
        self.addCleanup(patch.stopall); self.addCleanup(self.db.close)
    def body(self,action='room_memory_extract',room='!one:node',**kw):
        return dict(action=action,revision=self.accounts['alice']['revision'],room=room,**({'event':'$one'} if action=='room_memory_extract' else {}),**kw)
    def test_extraction_is_scoped_and_duplicate_does_not_infer(self):
        body=self.body(); result=subject.handle(self.app,'alice',body)
        self.assertEqual(result['room_memory_receipt']['state'],'saved')
        self.assertEqual(subject.handle(self.app,'alice',body),result)
        self.assertEqual(self.post.call_count,1)
        self.assertEqual(self.accounts['alice']['memories'],[])
        self.assertNotIn('room_memories',self.accounts['bob'])
        self.assertEqual(subject.bucket(self.accounts['alice'],'!two:node')['memories'],[])
        item=subject.bucket(self.accounts['alice'],'!one:node')['memories'][0]
        self.assertEqual(item['source_turn'],'$one'); self.assertEqual(item['audience'],'audience')
    def test_uncertain_inference_is_never_replayed(self):
        self.post.side_effect=TimeoutError()
        result=subject.handle(self.app,'alice',self.body())
        self.assertEqual(result['room_memory_receipt']['state'],'uncertain')
        subject.handle(self.app,'alice',self.body())
        self.assertEqual(self.post.call_count,1)
        self.assertNotIn('room_memories',self.accounts['alice'])
    def test_other_room_audience_and_private_memory_never_retrieved(self):
        subject.handle(self.app,'alice',self.body())
        self.accounts['alice']['memories']=[{'content':'PRIVATE BANK INFORMATION'}]
        self.accounts['alice']['personalization']={'personal':[{'name':'PRIVATE TAG','enabled':True}], 'work':[], 'style':{'tone':'direct'}}
        self.auth.return_value=('audience',None)
        context=subject.generation_context(self.app,None,'alice',self.accounts['alice'],'!one:node','concise')
        self.assertIn('I prefer concise replies.',context)
        self.assertNotIn('PRIVATE BANK',context); self.assertNotIn('PRIVATE TAG',context)
        self.auth.return_value=('new-audience',None)
        self.assertNotIn('I prefer concise replies.',subject.generation_context(self.app,None,'alice',self.accounts['alice'],'!one:node','concise'))
        self.assertNotIn('I prefer concise replies.',subject.generation_context(self.app,None,'alice',self.accounts['alice'],'!two:node','concise'))
    def test_scope_changes_during_model_call_discard(self):
        self.auth.side_effect=[('audience','I prefer concise replies.'),('changed','I prefer concise replies.')]
        self.assertEqual(subject.handle(self.app,'alice',self.body())['room_memory_receipt']['state'],'uncertain')
        self.assertNotIn('room_memories',self.accounts['alice'])
    def test_edit_delete_and_disabled_room(self):
        subject.handle(self.app,'alice',self.body())
        item=subject.bucket(self.accounts['alice'],'!one:node')['memories'][0]
        subject.handle(self.app,'alice',self.body('room_memory_save',id=item['id'],content='Edited preference',enabled=False))
        value=subject.bucket(self.accounts['alice'],'!one:node')['memories'][0]
        self.assertFalse(value['enabled']); self.assertEqual(value['content'],'Edited preference')
        subject.handle(self.app,'alice',self.body('room_memory_delete',id=item['id']))
        self.assertEqual(subject.bucket(self.accounts['alice'],'!one:node')['memories'],[])
        subject.handle(self.app,'alice',self.body('room_memory_preferences',enabled=False))
        self.assertEqual(subject.handle(self.app,'alice',dict(self.body(),event='$new'))['room_memory_receipt']['state'],'disabled')
        self.assertEqual(self.post.call_count,1)
    def test_old_revision_cannot_edit_and_client_cannot_supply_transcript(self):
        with self.assertRaises(Rejected):subject.handle(self.app,'alice',dict(self.body(),text='forged'))
        with self.assertRaises(Rejected):subject.handle(self.app,'alice',dict(self.body('room_memory_preferences',enabled=False),revision='old'))
        self.post.assert_not_called()
    def test_shared_free_capacity_is_checked_before_inference(self):
        self.accounts['alice']['memories']=[{}]*100
        self.assertEqual(subject.handle(self.app,'alice',self.body())['room_memory_receipt']['state'],'capacity')
        self.post.assert_not_called()
    def test_non_excerpt_and_secret_never_saved(self):
        self.response.json=lambda:{'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'memories':['invented claim','password=123']})}}]}
        self.assertEqual(subject.handle(self.app,'alice',self.body())['room_memory_receipt']['state'],'no_change')
        self.assertNotIn('room_memories',self.accounts['alice'])

class RoomMemoryAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.states=[{'type':'m.room.create','state_key':'','content':{'co.guduu.kind':'personal'}},
                     {'type':'m.room.member','state_key':'@me:node','content':{'membership':'join'}}]
        self.event={'event_id':'$own','room_id':'!one:node','sender':'@me:node','type':'m.room.message','content':{'msgtype':'m.text','body':'I prefer concise replies.'}}
        self.reads=[]
        self.app=SimpleNamespace(MATRIX='https://fixture',Rejected=Rejected,channel_identity=SimpleNamespace(actor_for=lambda app,who:'alice' if who=='@me:node' else 'other'))
        def read(app,http,url):
            self.reads.append(url)
            if url.endswith('/whoami'):return {'user_id':'@me:node'}
            if url.endswith('/state'):return self.states
            # A permitted private chat: only the conversation kind may refuse it.
            if 'guduu-direct-privacy' in url:return {'version':1,'enforced':True,'allowed':True}
            return self.event
        patch.object(subject,'read_json',side_effect=read).start();self.addCleanup(patch.stopall)
    def test_own_message_passes_but_other_sender_room_redaction_and_expiry_fail(self):
        self.assertEqual(subject.authorize(self.app,None,'alice','!one:node','$own')[1],'I prefer concise replies.')
        original=copy.deepcopy(self.event)
        for change in [{'sender':'@peer:node'},{'room_id':'!other:node'},{'unsigned':{'redacted_because':True}},{'content':dict(original['content'],**{'org.matrix.self_destruct_after':999})}]:
            self.event=dict(original,**change)
            with self.subTest(change=change),self.assertRaises(Rejected):subject.authorize(self.app,None,'alice','!one:node','$own')
    def test_voice_uses_only_sent_transcript_not_filename(self):
        self.event['content']={'msgtype':'m.audio','body':'voice.m4a','co.guduu.transcript':'I prefer concise replies.'}
        self.assertEqual(subject.authorize(self.app,None,'alice','!one:node','$own')[1],'I prefer concise replies.')
        del self.event['content']['co.guduu.transcript']
        with self.assertRaises(Rejected):subject.authorize(self.app,None,'alice','!one:node','$own')
    def test_private_chats_are_refused_before_any_message_is_read(self):
        for kind in ('direct.v1','friend.v1'):
            self.states[0]['content']['co.guduu.kind']=kind
            for event in ('$own',None):
                self.reads.clear()
                with self.subTest(kind=kind,event=event),self.assertRaises(Rejected):subject.authorize(self.app,None,'alice','!one:node',event)
                self.assertFalse([url for url in self.reads if '/event/' in url])
    def test_encryption_and_left_membership_fail(self):
        self.states.append({'type':'m.room.encryption','state_key':'','content':{}})
        with self.assertRaises(Rejected):subject.authorize(self.app,None,'alice','!one:node')
        self.states.pop();self.states[1]['content']['membership']='leave'
        with self.assertRaises(Rejected):subject.authorize(self.app,None,'alice','!one:node')

if __name__=='__main__':unittest.main()
