# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import asyncio
import json
import unittest
from unittest.mock import patch
import httpx
from guduu_personal.execution import dialogue_stream as stream
from guduu_personal.billing import task_budget
import test_history_recall as fixture

service=fixture.service


class Filters(unittest.TestCase):
    def test_all_chunk_boundaries_hide_internal_metadata_and_action_blocks(self):
        for raw in ('<guduu_next_prompt>"PRIVATE"</guduu_next_prompt>\nHello<guduu_memory_suggestions>["SECRET"]</guduu_memory_suggestions>',
                    '<guduu_action>{"tool":"SECRET"}</guduu_action>',
                    'Hello```guduu-action\n{"intent":"SECRET"}\n```',
                    '<think>SECRET</think>Hello'):
            for size in range(1,len(raw)+1):
                visible=stream.visible(raw[:size])
                self.assertNotIn('PRIVATE',visible);self.assertNotIn('SECRET',visible)
                self.assertNotIn('<',visible);self.assertNotIn('`',visible)
        self.assertEqual(stream.visible('<guduu_next_prompt>""</guduu_next_prompt>\nHello'),'Hello')

    def test_real_sse_deltas_arrive_before_final_receipt(self):
        seen=[]
        payload='data: '+json.dumps({'event':'delta','value':'Hello'})+'\n\n'
        payload+='data: '+json.dumps({'event':'result','value':{'status':200,'body':{'usage':{'total_tokens':2}}}})+'\n\n'
        async def run():
            async def handle(request):
                self.assertTrue(json.loads(request.content)['stream'])
                return httpx.Response(200,headers={'content-type':'text/event-stream'},text=payload)
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                result=await stream.receive(client,'https://fixture.invalid',{}, {},seen.append,5)
            self.assertEqual(seen,['Hello']);self.assertEqual(result.json()['usage']['total_tokens'],2)
        asyncio.run(run())

    def test_incomplete_stream_is_not_replayed(self):
        calls=[]
        async def run():
            async def handle(request):calls.append(request);return httpx.Response(200,headers={'content-type':'text/event-stream'},text='data: {"event":"delta","value":"Partial"}\n\n')
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                with self.assertRaisesRegex(ValueError,'STREAM_INCOMPLETE'):await stream.receive(client,'https://fixture.invalid',{}, {},lambda _:None,5)
        asyncio.run(run());self.assertEqual(len(calls),1)


class PreviewChecks(fixture.Recall):
    def test_pending_projection_is_revoked_on_forget_and_never_becomes_final_reply(self):
        self.enable();state=self.state();identity='a'*32
        with service.database() as c:
            account=service.account(c,'one');scope={'account':task_budget.account_fingerprint(account)}
            doc={'text':'Hello','model':'fixture'}
            c.execute('INSERT INTO turns(actor,id,thread,status,created,document) VALUES(?,?,?,?,?,?)',('one',identity,state['thread'],'pending',100,service.seal('one',identity,doc)))
        preview=stream.Preview(service,'one',identity,scope);preview.feed('Hello')
        with service.database() as c:
            doc=service.unseal('one',identity,c.execute('SELECT document FROM turns WHERE actor=? AND id=?',('one',identity)).fetchone()['document'])
            self.assertEqual(stream.projection(service,c,'one',account,doc,'pending'),'Hello')
            for status in ('succeeded','uncertain','stopped','discarded','budget_paused'):
                self.assertEqual(stream.projection(service,c,'one',account,doc,status),'')
            account['memory_suppressed']=['forgotten']
            self.assertEqual(stream.projection(service,c,'one',account,doc,'pending'),'')
            self.assertNotIn('reply',doc)

    def test_task_room_results_wait_for_final_live_authorization(self):
        with service.database() as c:
            account=service.account(c,'one')
            doc={'partial_reply':'private','stream_scope':{'account':task_budget.account_fingerprint(account)},
                 'authorized_read_results':{'tasks':{'rooms':['!room']}}}
            self.assertEqual(stream.projection(service,c,'one',account,doc,'pending'),'')

    def test_chat_preview_is_visible_while_pending_then_removed_from_storage(self):
        state=self.state();observed=[]
        async def generate(settings,*args,**kwargs):
            preview=settings['_preview'];preview.feed('<guduu_next_prompt>"SECRET"</guduu_next_prompt>\nHello')
            with service.database() as c:observed.extend(service.snapshot(c,'one')['turns'])
            return 'Hello',{}
        config={'endpoint':'unused','key':'fixture','model':'fixture','_optional_dispatch':('tools',),'_step_settings':lambda:{}}
        with patch.object(stream,'enabled',return_value=True),patch.object(service,'model_settings',side_effect=lambda *args,**kwargs:dict(config)),patch.object(service,'generate',generate):
            result=self.call(dict(action='send',revision=state['revision'],thread=state['thread'],id='a'*32,text='Hello',consent=True))
        self.assertEqual(observed[0]['partial_reply'],'Hello');self.assertIsNone(observed[0]['reply'])
        self.assertEqual(result.json['turns'][0]['reply'],'Hello');self.assertEqual(result.json['turns'][0]['partial_reply'],'')
        with service.database() as c:
            row=c.execute('SELECT document FROM turns WHERE actor=? AND id=?',('one','a'*32)).fetchone()
            doc=service.unseal('one','a'*32,row['document'])
            self.assertNotIn('partial_reply',doc);self.assertNotIn('stream_scope',doc)
